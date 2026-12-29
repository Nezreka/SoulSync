"""Expand a Library-v2 artist with their full provider discography.

Lidarr shows *everything* an artist ever released (from its metadata provider)
and lets the user monitor any album/EP/single — owned or not. This module does
the same for Library v2: it fetches the artist's discography through SoulSync's
existing source-priority lookup (``core/metadata/discography.py`` — Spotify,
Deezer, iTunes, … with fallback) and persists every release as a ``lib2_albums``
row.

Persistence rules:
- Releases the library already has (matched by provider id or normalized title)
  are *enriched* in place (fill missing ids/artwork/dates/track counts) and keep
  ``origin='library'``.
- Genuinely new releases are inserted with ``origin='discography'`` and
  ``monitored=0`` — pure metadata, no wishlist side effects. Monitoring stays an
  explicit user action (the monitor endpoint materializes the tracklist and
  mirrors to the wishlist). ONE exception: on a *re*-expansion of a monitored
  artist, newly DISCOVERED releases are auto-monitored according to
  ``monitor_new_items``: 'all' accepts every discovery, while 'new' accepts
  only a dated release newer than the newest release known before this sync.
  Their ids come back in ``auto_monitor_album_ids`` so the caller can
  materialize + mirror them. The first expansion never does this — it would
  queue the whole back catalog in one click.
- Releases that disappeared from the provider are pruned again, but only when
  they are still pristine (no tracks, not monitored, origin='discography').
"""

from __future__ import annotations

import threading
from contextlib import closing
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

from .importer import normalize_name, release_title_key

logger = get_logger("library2.discography")

# Buckets for matching provider releases against library rows whose
# album_type came from the legacy one-track heuristic ('single' vs rest).
_SINGLE_TYPES = {"single"}
_sync_locks: Dict[tuple[str, int], threading.RLock] = {}
_sync_locks_guard = threading.Lock()


def _sync_lock(database, artist_id: int) -> threading.RLock:
    """One in-process refresh sequence per database + artist."""
    database_key = str(getattr(database, "database_path", id(database)))
    key = (database_key, int(artist_id))
    with _sync_locks_guard:
        lock = _sync_locks.get(key)
        if lock is None:
            lock = _sync_locks.setdefault(key, threading.RLock())
        return lock


def _bucket(album_type: str) -> str:
    return "single" if (album_type or "").lower() in _SINGLE_TYPES else "release"


def _stamp_release_types(cursor: Any, album_id: Any, release_group_id: Any, release: Any) -> None:
    """A MusicBrainz listing says what kind each release is (live,
    soundtrack, ...): keep it with the group, for the artist page (#2055)."""
    from core.library2.release_group_types import stamp
    kinds = [str(v).strip().lower() for v in (getattr(release, "secondary_types", None) or []) if v]
    stamp(cursor, album_id, release_group_id, kinds)


def _release_status_lookup(conn: Any, artist: Any, artist_id: int, profile_id: int,
                           source: Any, provider_result: Any,
                           source_artist_ids: Dict[str, Any]) -> tuple:
    """#2175: the MusicBrainz statuses this artist lets through, and each
    release group's statuses when they keep anything out. Only a
    MusicBrainz catalogue has them: any other source gets (allowed, None)
    and nothing is kept out by status."""
    from core.release_statuses import fetch_group_statuses, is_restrictive

    allowed = _artist_content_filters(conn, artist_id, profile_id).get("release_statuses")
    if source != "musicbrainz" or not is_restrictive(allowed):
        return allowed, None
    keys = artist.keys() if hasattr(artist, "keys") else ()
    mbid = (getattr(provider_result, "provider_entity_id", None)
            or source_artist_ids.get("musicbrainz")
            or (artist["musicbrainz_id"] if "musicbrainz_id" in keys else None))
    if not mbid:
        return allowed, None
    return allowed, fetch_group_statuses(str(mbid))


def _group_statuses_for(group_statuses: Any, release_group_id: Any) -> Any:
    """A release group's statuses from the lookup, None when not known."""
    if not group_statuses or not release_group_id:
        return None
    return group_statuses.get(str(release_group_id).strip().lower())


def _statuses_allowed(statuses: Any, allowed: Any) -> bool:
    from core.release_statuses import statuses_pass
    return statuses_pass(statuses, allowed)


def _stamp_release_statuses(cursor: Any, album_id: Any, release_group_id: Any,
                            statuses: Any) -> None:
    """Keep what MusicBrainz said, so the Discography Refresh findings can
    go by it without asking again (#2175)."""
    if statuses is None:
        return
    from core.release_statuses import stamp
    stamp(cursor, album_id, release_group_id, statuses)


def _normalize_type(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if value in {"album", "single", "ep", "compilation", "live"}:
        return value
    if value in {"appears_on", "appears-on"}:
        return "compilation"
    return "album"


def _existing_release_index(conn, artist_id: int) -> Dict[str, List[Dict[str, Any]]]:
    """Index the artist's current lib2 releases by normalized title: an alias
    that files under its main artist finds the ones that moved there (#2948)."""
    from core.library2.alias_filing import family
    holders = family(conn, artist_id)
    rows = conn.execute(
        f"""SELECT DISTINCT al.id, al.title, al.album_type, al.origin, al.spotify_id,
                  al.external_ids, al.musicbrainz_release_group_id,
                  al.monitored, al.release_date, al.year,
                  al.expected_track_count, al.track_count,
                  (SELECT COUNT(*) FROM lib2_tracks t WHERE t.album_id = al.id) AS track_rows
             FROM lib2_album_artists aa JOIN lib2_albums al ON al.id = aa.album_id
            WHERE aa.artist_id IN ({','.join('?' for _ in holders)})""",
        holders,
    ).fetchall()
    index: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        index.setdefault(release_title_key(r["title"]), []).append(dict(r))
    return index


def _external_ids(raw: Any) -> Dict[str, str]:
    import json

    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    return {
        str(source).strip().lower(): str(provider_id).strip()
        for source, provider_id in value.items()
        if str(source).strip() and str(provider_id).strip()
    }


def _link_release_artists(
    conn, album_id: int, primary_artist_id: int, primary_artist_name: str,
    artist_credits: Any, source: Optional[str],
) -> None:
    """Link a provider release to every explicit album artist credit.

    The artist whose discography was requested remains the stable primary
    owner of the row.  Additional provider credits make the same album
    reachable from their Library pages without duplicating the release.
    """
    from core.library2.autolink import find_or_create_artist

    names = []
    seen = set()
    for credit in artist_credits or ():
        if isinstance(credit, dict):
            raw_name = credit.get("name")
            provider_id = credit.get("id") or credit.get("provider_id")
        else:
            raw_name = getattr(credit, "name", credit)
            provider_id = getattr(credit, "provider_id", None)
        name = str(raw_name or "").strip()
        key = normalize_name(name)
        if not key or key == normalize_name("Unknown Artist") or key in seen:
            continue
        seen.add(key)
        names.append((name, key, str(provider_id).strip() if provider_id else None))

    primary_key = normalize_name(primary_artist_name)
    conn.execute(
        "INSERT OR IGNORE INTO lib2_album_artists(album_id, artist_id, role) "
        "VALUES(?,?, 'primary')",
        (album_id, primary_artist_id),
    )
    for name, key, provider_id in names:
        # the primary credit is primary_artist_id already: resolving it was
        # a lookup (and maybe a stray artist row) thrown away, inside the
        # write transaction. review 5 R5-E-3
        if key == primary_key:
            continue
        credited_id = find_or_create_artist(
            conn,
            name,
            spotify_id=provider_id,
            source=source,
        )
        if credited_id is None or int(credited_id) == int(primary_artist_id):
            continue
        conn.execute(
            "INSERT INTO lib2_album_artists(album_id, artist_id, role) "
            "VALUES(?,?, 'featured') ON CONFLICT(album_id, artist_id) DO NOTHING",
            (album_id, credited_id),
        )


def _merge_external_id_details(raw: Any, source: Optional[str],
                               provider_id: str) -> tuple[str, bool]:
    """Add/refresh one source's id — but never silently clobber an existing,
    DIFFERING id of the same source (G1). A cross-bucket title-fallback match
    (see ``_match_existing``) can hand this a release that legitimately
    belongs to a different catalog entry; overwriting here would poison the
    row's identity (the next tracklist fetch then resolves the wrong
    release). The row's id stays untouched; the second element reports the
    conflict so the caller can keep the alternative id as an edition
    (§62.6 Stufe 2) instead of losing it."""
    import json

    values = _external_ids(raw)
    conflicted = False
    if source and provider_id:
        key = str(source).strip().lower()
        candidate = str(provider_id).strip()
        current = values.get(key)
        if current and current != candidate:
            conflicted = True
            logger.info(
                "discography external-id conflict for source=%s: keeping %s, "
                "recording %s as alternative edition", key, current, candidate,
            )
        else:
            values[key] = candidate
    return json.dumps(values, sort_keys=True, separators=(",", ":")), conflicted


def _merge_external_id(raw: Any, source: Optional[str], provider_id: str) -> str:
    merged, _ = _merge_external_id_details(raw, source, provider_id)
    return merged


def _release_date_key(release_date: Any, year: Any = None) -> Optional[tuple[int, int, int]]:
    """Normalize provider/legacy partial dates for deterministic age ordering."""
    import re

    text = str(release_date or "").strip()
    match = re.match(r"^(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?", text)
    if match:
        candidate = (
            int(match.group(1)),
            int(match.group(2) or 1),
            int(match.group(3) or 1),
        )
    else:
        try:
            candidate = (int(year), 1, 1)
        except (TypeError, ValueError):
            return None
    try:
        datetime(*candidate)
    except ValueError:
        return None
    return candidate


def _synced_at_date_key(synced_at: Any) -> Optional[tuple[int, int, int]]:
    """Date part of ``discography_synced_at``, or ``None`` if unusable.

    dd28-51: both sides are naive dates, so this is a plain date comparison,
    not a timezone conversion.
    """
    import re

    match = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", str(synced_at or "").strip())
    if not match:
        return None
    candidate = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    try:
        datetime(*candidate)
    except ValueError:
        return None
    return candidate


def _should_auto_monitor(
    policy: str,
    *,
    eligible_reexpansion: bool,
    release_date: Any,
    year: Any,
    newest_existing: Optional[tuple[int, int, int]],
    synced_before: Optional[tuple[int, int, int]] = None,
) -> bool:
    """Apply the single monitor-new-items policy for one discovered release."""
    if not eligible_reexpansion or policy == "none":
        return False
    if policy == "all":
        return True
    if policy != "new" or newest_existing is None:
        return False
    # dd28-43: ``_release_date_key`` fills missing parts with 1, so a bare year
    # became a "date" of Jan 1 and an undated back-catalog release could clear
    # the bar. Guide §5 is explicit that 'new' takes only unambiguously new,
    # DATED releases — so the candidate needs all three parts. (The baseline
    # keeps the lenient key: it is a floor, and a lenient floor is the higher,
    # more conservative one.)
    candidate = _full_release_date_key(release_date)
    if candidate is None:
        return False
    if candidate > newest_existing:
        return True
    # dd28-51: ``newest_existing`` is the newest date in the catalog, which is
    # not the same as "the newest thing we had already seen". A back-catalog
    # release delivered late in an earlier run — or a pre-announced future
    # release — sits in that maximum and can mask a genuinely new release with
    # an equal or earlier date. A dated release published since the PREVIOUS
    # sync is new by definition, whatever the inflated bar says. This only ever
    # widens: an undated or genuinely older release still cannot qualify,
    # because it must carry a full date at or after that stamp.
    if synced_before is not None and candidate >= synced_before:
        return True
    return False


_CONTENT_FILTER_DEFAULTS = {
    # live albums. live tracks on other releases are include_live_tracks,
    # which follows this one until it is set (#2082)
    "include_live": False,
    "include_remixes": False,
    "include_acoustic": False,
    "include_compilations": False,
    "include_instrumentals": False,
    # upstream c63800221: only tracks credited to the watched artist
    "include_other_artists": False,
    # the watchlist's release types (3.6.1's _should_include_release): a new
    # single for an artist with Singles off is not wishlisted. on by default
    "include_albums": True,
    "include_eps": True,
    "include_singles": True,
}


def _release_type_included(track_count: Any, filters: Dict[str, bool],
                           total_ms: Any = None) -> bool:
    """3.6.1's release types by the store rule: 1-3 tracks under 30 min a
    single, 4-6 an EP, else an album (count alone when the runtime isn't
    known). A release whose count isn't known yet is let through, as 3.6.1
    did on error."""
    from core.metadata.release_type import release_type_from_shape
    try:
        count = int(track_count or 0)
    except (TypeError, ValueError):
        return True
    if count <= 0:
        return True
    kind = release_type_from_shape(count, total_ms)
    return filters.get({"album": "include_albums", "ep": "include_eps"}.get(
        kind, "include_singles"), True)


def _artist_content_filters(conn, artist_id: int, profile_id: int = 1) -> Dict[str, bool]:
    """The watchlist's release types and Live/Remix/Acoustic/Compilation/
    Instrumental opt-ins for one artist, same semantics ``core.watchlist_scanner
    ._should_include_track`` used to enforce before the native discography
    path replaced it (review A3).

    Read from the watchlist of the profile the releases are wished for. It
    always read the admin's row, so a member who turned singles off for an
    artist still got its singles. A profile without a row of its own for the
    artist reads the admin's, and an artist on no watchlist (e.g. a V2-native
    import) falls back to the same exclude-by-default values a fresh
    watchlist row would have."""
    from core.library2.artist_settings import get_artist_settings

    for pid in dict.fromkeys((int(profile_id or 1), 1)):
        try:
            settings = get_artist_settings(conn, artist_id, profile_id=pid)
        except Exception:  # noqa: BLE001 - no row for this profile, try the next
            continue
        filters = {
            key: bool(settings.get(key, default))
            for key, default in _CONTENT_FILTER_DEFAULTS.items()
        }
        live_tracks = settings.get("include_live_tracks")
        filters["include_live_tracks"] = (
            filters["include_live"] if live_tracks is None else bool(live_tracks))
        # #2175: the MusicBrainz statuses this artist lets through
        filters["release_statuses"] = tuple(
            settings.get("effective_release_statuses") or _library_release_statuses())
        return filters
    return {**_CONTENT_FILTER_DEFAULTS, "release_statuses": _library_release_statuses()}


def _library_release_statuses() -> tuple:
    from core.release_statuses import library_statuses
    try:
        from core.settings import config_manager
    except Exception:  # noqa: BLE001 - no config reads as every status
        config_manager = None
    return library_statuses(config_manager)


def _full_release_date_key(release_date: Any) -> Optional[tuple[int, int, int]]:
    """A yyyy-mm-dd key ONLY when the raw date really carries all three parts.

    The §62.3 date+count fallback must never fire on a bare year/month —
    two different same-year releases with equal track counts are common."""
    import re

    match = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", str(release_date or "").strip())
    if not match:
        return None
    candidate = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    try:
        datetime(*candidate)
    except ValueError:
        return None
    return candidate


def _expected_count(row: Dict[str, Any]) -> Optional[int]:
    value = row.get("expected_track_count")
    if value is None:
        value = row.get("track_count")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _row_year(row: Dict[str, Any]) -> Optional[str]:
    value = str(row.get("release_date") or row.get("year") or "")[:4]
    return value if value.isdigit() and value != "0000" else None


def _rows_are_several_releases(rows: List[Dict[str, Any]], bucket: str) -> bool:
    """the library already holds this name under more than one year"""
    years = {_row_year(row) for row in rows
             if row.get("origin") == "library" and _bucket(row["album_type"]) == bucket}
    return len(years - {None}) > 1


def _names_listed_several_times(releases: Any) -> set:
    """(title key, bucket) of every name the provider lists under more than
    one year: weezer's six "weezer"s."""
    years: Dict[tuple, set] = {}
    for release in releases:
        year = _row_year({"release_date": release.release_date, "year": release.year})
        if year:
            years.setdefault((release_title_key(release.title),
                              _bucket(_normalize_type(release.album_type))), set()).add(year)
    return {key for key, found in years.items() if len(found) > 1}


def _match_existing(index: Dict[str, List[Dict[str, Any]]], *, title: str,
                    album_type: str, provider_id: str, source: Optional[str],
                    release_date: Any = None,
                    track_count: Any = None,
                    release_group_id: Optional[str] = None,
                    year: Any = None,
                    several: bool = False,
                    ) -> Optional[Dict[str, Any]]:
    """Find the library row a provider release corresponds to, if any.

    ``several``: this name is several releases of the artist (weezer's
    "weezer" of 1994, 2001, 2008, 2016; #2110). The name alone then says
    nothing: the row of the same year takes it, one with no year yet may, and
    a release of a year nobody holds gets its own row."""
    # 1) Provider-id match beats everything (exact release identity).
    #    A MusicBrainz release GROUP is matched against the column that holds
    #    group ids — not against external_ids, which is the release namespace.
    #    Without this the group id would find no row on the second sync and
    #    every MB release would be inserted a second time.
    if release_group_id:
        for candidates in index.values():
            for row in candidates:
                if row["musicbrainz_release_group_id"] == release_group_id:
                    return row
    if provider_id:
        for candidates in index.values():
            for row in candidates:
                if source == "spotify" and row["spotify_id"] == provider_id:
                    return row
                external_ids = _external_ids(row["external_ids"])
                if source and external_ids.get(source.lower()) == provider_id:
                    return row
    # 2) Normalized-title match, preferring the same single-vs-release bucket
    #    (legacy imports classify by track count, so ep<->album mismatches are
    #    expected and still count as the same release). release_title_key
    #    (§62.3) folds width/punctuation variants so quote-less provider
    #    spellings of the same title still land on the library row.
    candidates = index.get(release_title_key(title)) or []
    want = _bucket(album_type)
    if several or _rows_are_several_releases(candidates, want):
        wanted_year = _row_year({"release_date": release_date, "year": year})
        pool = [row for row in candidates if _bucket(row["album_type"]) == want]
        for row in pool:
            if wanted_year and _row_year(row) == wanted_year:
                return row
        for row in pool:
            if _row_year(row) is None:
                return row
        return None
    for row in candidates:
        if _bucket(row["album_type"]) == want:
            return row
    # Cross-bucket fallback (e.g. a legacy single filed as 'album') is only
    # safe when the provider release has no id of its own (G1): a Single
    # that DOES carry its own provider id but matches no library row is
    # genuinely new — not a legacy-misclassified duplicate of the Album
    # sharing its title — and must get its own row instead of a random
    # candidates[0] pick that would then poison that row's external_ids.
    if not provider_id:
        if candidates:
            return candidates[0]
    # 3) §62.6 Stufe 1: same full release day + same track count + same
    #    bucket = the same release group under a different provider release
    #    (JP vs. international edition, re-issue with a translated title).
    #    Titles diverge across scripts/languages, so they get no vote here;
    #    the guard is uniqueness — with two or more candidates (e.g. three
    #    1-track singles dropped the same day) nothing is merged.
    provider_key = _full_release_date_key(release_date)
    try:
        provider_count = int(track_count) if track_count is not None else None
    except (TypeError, ValueError):
        provider_count = None
    if provider_key is None or provider_count is None:
        return None
    day_matches = [
        row
        for rows in index.values()
        for row in rows
        if _bucket(row["album_type"]) == want
        and _full_release_date_key(row["release_date"]) == provider_key
        and _expected_count(row) == provider_count
    ]
    if len(day_matches) == 1:
        return day_matches[0]
    return None


def _resolve_group(database, artist_id: int) -> List[int]:
    from core.library2.artist_aliases import resolve_alias_group
    with closing(database._get_connection()) as conn:
        return resolve_alias_group(conn, artist_id)


def _aggregate_group_stats(requested_id: int, per_member: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    """Combine per-member stats into one dict, keyed on the requested member's
    own scalar fields (source/is_complete/...) so its meaning is unambiguous —
    a group can legitimately span different providers per member."""
    base = per_member.get(requested_id) or next(iter(per_member.values()), {})
    aggregate = dict(base)
    for key in ("added", "enriched", "removed", "total"):
        aggregate[key] = sum(int(s.get(key) or 0) for s in per_member.values())
    aggregate["auto_monitor_album_ids"] = [
        album_id
        for s in per_member.values()
        for album_id in (s.get("auto_monitor_album_ids") or [])
    ]
    aggregate["group"] = list(per_member.keys())
    aggregate["members"] = per_member
    return aggregate


#: a catalogue the player fetched is asked for again after this long
PLAYER_LISTING_DAYS = 7


def player_listing_due(database, artist_id: int) -> bool:
    """May the player's artist page fetch this artist's catalogue now?

    A first walk files nothing as a new release, so anybody's may be the first.
    After that a watched artist's new releases have to be found by the watch
    (the refresh job, Update Discography): a walk that doesn't wish for them
    files them as known, and they would never be downloaded.
    """
    from core.library2.artist_settings import watching_profile_ids

    due = False
    group = _resolve_group(database, artist_id)
    with closing(database._get_connection()) as conn:
        for member_id in group:
            row = conn.execute(
                """SELECT a.monitored, a.discography_synced_at AS synced,
                          a.discography_synced_at < datetime('now', ?) AS old,
                          EXISTS(SELECT 1 FROM lib2_album_artists aa
                                   JOIN lib2_albums al ON al.id = aa.album_id
                                  WHERE aa.artist_id = a.id AND al.origin = 'discography') AS listed
                     FROM lib2_artists a WHERE a.id = ?""",
                (f"-{PLAYER_LISTING_DAYS} days", member_id)).fetchone()
            if row is None:
                continue
            if row["synced"] is None and not row["listed"]:
                due = True
            elif row["monitored"] or watching_profile_ids(conn, member_id):
                return False
            elif row["synced"] is None or row["old"]:
                due = True
    return due


def expand_artist_discography(database, artist_id: int) -> Dict[str, Any]:
    """Fetch and persist one artist catalog under the shared sync boundary.

    §40: a standalone artist (no linked aliases — the overwhelming common
    case) behaves exactly as before: one lock, one fetch, the original stats
    shape untouched. A linked alias group (docs §24) fans out instead — every
    member gets its own unchanged fetch+persist call (its own ``lib2_albums``
    rows, no ``primary_artist_id`` reassignment), because a member is only
    ever linked when its provider catalog is NOT reachable through any other
    member's own external ids; a click on any one member must refresh all of
    them or "Update Discography" would keep missing the other alias's
    releases (see docs §24.3 for why the sweep job must NOT do this same
    fan-out per group member — that would multiply fetches by group size).
    """
    members = _resolve_group(database, artist_id)
    if len(members) == 1:
        with _sync_lock(database, artist_id):
            return _expand_artist_discography(database, artist_id)

    per_member: Dict[int, Dict[str, Any]] = {}
    for member_id in members:
        with _sync_lock(database, member_id):
            try:
                per_member[member_id] = _expand_artist_discography(database, member_id)
            except Exception as e:  # noqa: BLE001
                logger.warning(
                    "Alias-group discography fetch failed for artist %s "
                    "(group requested via %s): %s", member_id, artist_id, e)
                per_member[member_id] = {
                    "added": 0, "enriched": 0, "removed": 0, "total": 0,
                    "auto_monitor_album_ids": [], "error": str(e),
                }
    return _aggregate_group_stats(artist_id, per_member)


def _expand_artist_discography(
    database, artist_id: int, *, defer_auto_monitor: bool = False,
    filter_profile_id: int = 1,
) -> Dict[str, Any]:
    """Fetch + persist the artist's full discography. Returns stats.

    Safe to re-run: existing rows are enriched, not duplicated; pruning only
    touches pristine provider-only rows that vanished from the provider.
    ``filter_profile_id`` is the profile whose watchlist settings decide which
    new releases are auto-monitored (the one they are wished for).
    """
    import json

    stats: Dict[str, Any] = {
        "added": 0, "enriched": 0, "removed": 0, "total": 0,
        "source": None, "is_complete": None, "snapshot_changed": None,
        "prune_skipped": False, "auto_monitor_album_ids": [],
    }
    new_album_ids: List[int] = []
    with closing(database._get_connection()) as conn:
        artist = conn.execute(
            "SELECT id, name, spotify_id, external_ids, quality_profile_id, monitored, monitor_new_items, "
            "discography_synced_at, musicbrainz_id FROM lib2_artists WHERE id=?",
            (artist_id,),
        ).fetchone()
        if not artist:
            raise ValueError(f"Artist {artist_id} not found")

        # Retry interrupted/failed auto-monitor materialization independently
        # of whether the provider catalog still considers the release "new".
        # ``idle`` + no rows also recovers albums stranded by pre-marker builds.
        # G8: joins through lib2_album_artists like _existing_release_index
        # and the prune query below — filtering on primary_artist_id alone
        # would silently skip an album whose primary is a different (linked)
        # artist, leaving it stuck forever.
        retry_rows = conn.execute(
            """SELECT al.id FROM lib2_album_artists aa
                JOIN lib2_albums al ON al.id = aa.album_id
                WHERE aa.artist_id=? AND al.origin='discography'
                  AND al.monitored=1
                  AND (
                      al.tracklist_status='pending'
                      OR (al.tracklist_status='failed' AND (
                          al.tracklist_retry_at IS NULL
                          OR al.tracklist_retry_at <= CURRENT_TIMESTAMP
                      ))
                      OR (al.tracklist_status='idle' AND NOT EXISTS (
                          SELECT 1 FROM lib2_tracks t WHERE t.album_id=al.id
                      ))
                  )
                ORDER BY al.id""",
            (artist_id,),
        ).fetchall()
        stats["auto_monitor_album_ids"] = [row["id"] for row in retry_rows]

        source_artist_ids = {}
        try:
            source_artist_ids.update(json.loads(artist["external_ids"] or "{}"))
        except (TypeError, ValueError):
            logger.warning("Artist %s has invalid external_ids JSON", artist_id)
        if artist["spotify_id"]:
            source_artist_ids["spotify"] = artist["spotify_id"]

        from core.library2.provider_adapters import fetch_artist_discography
        provider_result = fetch_artist_discography(
            artist["name"], source_artist_ids=source_artist_ids)
        if provider_result is None:
            return stats
        source = provider_result.provider
        stats["source"] = source
        stats["total"] = len(provider_result.releases)
        stats["is_complete"] = provider_result.is_complete

        # #2175: asked before any write, so no transaction waits on MusicBrainz
        allowed_statuses, group_statuses = _release_status_lookup(
            conn, artist, artist_id, filter_profile_id, source, provider_result,
            source_artist_ids)

        from core.library2.provider_snapshots import record_provider_snapshot
        snapshot_write = record_provider_snapshot(
            conn,
            provider=source,
            entity_type="artist",
            entity_id=artist_id,
            scope="discography",
            provider_entity_id=provider_result.provider_entity_id,
            etag=provider_result.etag,
            provider_version=provider_result.provider_version,
            parser_version=provider_result.parser_version,
            payload=provider_result.snapshot_payload(),
            is_complete=provider_result.is_complete,
            cursor=provider_result.cursor,
            page_count=provider_result.page_count,
        )
        stats["snapshot_changed"] = snapshot_write.payload_changed

        index = _existing_release_index(conn, artist_id)
        # "Monitor new items" applies to releases DISCOVERED after the catalog
        # was first expanded — never to the first expansion itself (that would
        # queue an artist's whole back catalog in one click). The explicit
        # ``discography_synced_at`` marker survives even when every provider
        # row has since been claimed or monitored (the old "any pristine
        # discography row left?" heuristic did not).
        had_discography = artist["discography_synced_at"] is not None or any(
            row["origin"] == "discography"
            for rows in index.values() for row in rows
        )
        monitor_new_policy = artist["monitor_new_items"] or "all"
        eligible_reexpansion = bool(had_discography and artist["monitored"])
        content_filters = (
            _artist_content_filters(conn, artist_id, filter_profile_id)
            if eligible_reexpansion else None
        )
        existing_dates = [
            key
            for rows in index.values()
            for row in rows
            if (key := _release_date_key(row["release_date"], row["year"])) is not None
        ]
        # Fixed pre-sync cutoff: provider ordering must not decide whether two
        # releases discovered in the same snapshot count as new.
        newest_existing = max(existing_dates) if existing_dates else None
        # dd28-51: the PREVIOUS sync stamp — this run overwrites it afterwards,
        # so it still describes the snapshot the index above was built from.
        synced_before = _synced_at_date_key(artist["discography_synced_at"])
        from core.library2.profile_lookup import default_quality_profile_id
        fallback_profile = default_quality_profile_id(conn)
        seen_ids: set = set()
        cursor = conn.cursor()

        several_names = _names_listed_several_times(provider_result.releases)
        for release in provider_result.releases:
            title = release.title
            provider_id = release.provider_id
            album_type = _normalize_type(release.album_type)
            release_date = release.release_date
            year = release.year
            track_count = release.track_count or None
            image_url = release.image_url
            spotify_id = provider_id if source == "spotify" else None
            # Only MusicBrainz has release groups, and only MusicBrainz ids may
            # land in the MusicBrainz column; another provider's `release_group_id`
            # (the field exists on more than one Album dataclass) is not an mbid.
            release_group_id = (
                release.release_group_id if source == "musicbrainz" else None)
            # When the provider id IS the group id, external_ids must NOT
            # receive it: that key is the concrete release, which is what a
            # file's MUSICBRAINZ_ALBUMID tag and the /release/ link both mean.
            id_is_group = source == "musicbrainz" and release.provider_id_is_release_group
            external_ids = (
                json.dumps({source: provider_id})
                if (source and provider_id and not id_is_group) else "{}"
            )
            auto_monitor_release = _should_auto_monitor(
                monitor_new_policy,
                eligible_reexpansion=eligible_reexpansion,
                release_date=release_date,
                year=year,
                newest_existing=newest_existing,
                synced_before=synced_before,
            )
            if (auto_monitor_release and content_filters is not None
                    and not _release_type_included(track_count, content_filters)):
                auto_monitor_release = False
            release_statuses = _group_statuses_for(group_statuses, release_group_id)
            if (auto_monitor_release and content_filters is not None
                    and not _statuses_allowed(release_statuses, allowed_statuses)):
                auto_monitor_release = False
            if (
                auto_monitor_release
                and content_filters is not None
                and not content_filters["include_compilations"]
            ):
                from core.watchlist_scanner import is_compilation_album

                if is_compilation_album(title):
                    auto_monitor_release = False
            # a live album with Live albums off is not a new release to want,
            # the same release rule the discography refresh job reads (#2117)
            if (auto_monitor_release and content_filters is not None
                    and _track_content_excluded(title or "", title or "", content_filters)):
                auto_monitor_release = False

            existing = _match_existing(index, title=title, album_type=album_type,
                                       provider_id=provider_id, source=source,
                                       release_group_id=release_group_id,
                                       release_date=release_date,
                                       track_count=track_count, year=year,
                                       several=(release_title_key(title),
                                                _bucket(album_type)) in several_names)
            if existing:
                seen_ids.add(existing["id"])
                # the next release of this name must see whose year this row is
                existing["release_date"] = existing.get("release_date") or release_date
                existing["year"] = existing.get("year") or year
                merged_external_ids, id_conflict = _merge_external_id_details(
                    existing["external_ids"], source,
                    "" if id_is_group else provider_id)
                cursor.execute(
                    """UPDATE lib2_albums SET
                           spotify_id = COALESCE(spotify_id, ?),
                           image_url = COALESCE(image_url, ?),
                           release_date = COALESCE(release_date, ?),
                           year = COALESCE(year, ?),
                           expected_track_count = CASE
                               WHEN COALESCE(canonical_locked, 0) = 1
                                    OR ?
                               THEN expected_track_count
                               ELSE MAX(
                                   COALESCE(expected_track_count, 0),
                                   COALESCE(?, 0)
                               )
                           END,
                           external_ids = ?,
                           musicbrainz_release_group_id = COALESCE(
                               NULLIF(musicbrainz_release_group_id, ''), ?),
                           updated_at = CURRENT_TIMESTAMP
                       WHERE id = ?""",
                    (spotify_id, image_url, release_date, year,
                    bool(id_conflict), track_count,
                    merged_external_ids, release_group_id, existing["id"]),
                )
                existing["external_ids"] = merged_external_ids
                if release_group_id and not existing["musicbrainz_release_group_id"]:
                    existing["musicbrainz_release_group_id"] = release_group_id
                if release_group_id and str(
                        existing["musicbrainz_release_group_id"]).lower() == str(release_group_id).lower():
                    _stamp_release_types(cursor, existing["id"], release_group_id, release)
                    _stamp_release_statuses(cursor, existing["id"], release_group_id,
                                            release_statuses)
                if id_conflict:
                    from core.library2.editions import record_alternative_edition
                    record_alternative_edition(
                        cursor, existing["id"], source=source,
                        provider_id=provider_id, title=title,
                        release_date=release_date, track_count=track_count)
                _link_release_artists(
                    conn,
                    existing["id"],
                    artist_id,
                    artist["name"],
                    release.artist_credits,
                    source,
                )
                from core.library2.release_kind import confirm_release_kind
                confirm_release_kind(cursor, existing['id'], album_type)
                stats["enriched"] += 1
                continue

            cursor.execute(
                """INSERT INTO lib2_albums(primary_artist_id, title, album_type,
                       release_date, year, spotify_id, external_ids, image_url,
                       track_count, expected_track_count, origin, monitored,
                       quality_profile_id, musicbrainz_release_group_id)
                   VALUES(?,?,?,?,?,?,?,?,?,?, 'discography', ?, ?, ?)""",
                (artist_id, title, album_type, release_date, year, spotify_id,
                 external_ids, image_url, track_count, track_count,
                 1 if auto_monitor_release and not defer_auto_monitor else 0,
                 artist["quality_profile_id"] or fallback_profile,
                 release_group_id),
            )
            new_id = cursor.lastrowid
            from core.library2.release_kind import confirm_release_kind
            confirm_release_kind(cursor, new_id, album_type)
            if release_group_id:
                _stamp_release_types(cursor, new_id, release_group_id, release)
                _stamp_release_statuses(cursor, new_id, release_group_id, release_statuses)
            seen_ids.add(new_id)
            if auto_monitor_release:
                if not defer_auto_monitor:
                    cursor.execute(
                        "UPDATE lib2_albums SET tracklist_status='pending', "
                        "tracklist_error=NULL, tracklist_retry_at=NULL WHERE id=?",
                        (new_id,),
                    )
                    from core.library2.monitor_rules import (
                        PROVENANCE_NEW_RELEASE, record_rule)
                    record_rule(conn, "album", new_id, True, PROVENANCE_NEW_RELEASE)
                stats["auto_monitor_album_ids"].append(new_id)
            _link_release_artists(
                conn,
                new_id,
                artist_id,
                artist["name"],
                release.artist_credits,
                source,
            )
            # ARCH-01: the row appended here is read back by _match_existing
            # for every LATER release in the same run, so it has to carry the
            # same field contract _existing_release_index loads — a missing key
            # is a KeyError that aborts the run before its commit.
            index.setdefault(release_title_key(title), []).append({
                "id": new_id, "title": title, "album_type": album_type,
                "origin": "discography", "spotify_id": spotify_id,
                "external_ids": external_ids,
                "musicbrainz_release_group_id": release_group_id,
                "monitored": 0, "track_rows": 0,
                "release_date": release_date, "year": year,
                "expected_track_count": track_count, "track_count": track_count,
            })
            stats["added"] += 1
            new_album_ids.append(new_id)

        from core.library2.edition_selection import select_automatic_album_ids
        selected_ids = select_automatic_album_ids(conn, stats['auto_monitor_album_ids'])
        rejected_new = set(stats['auto_monitor_album_ids']) - set(selected_ids)
        for rejected in rejected_new & set(new_album_ids):
            # Undo only the automatic intent minted in this transaction.
            # Neither an existing user's choice nor a file is discarded.
            conn.execute("UPDATE lib2_albums SET monitored=0 WHERE id=?", (rejected,))
            conn.execute("DELETE FROM lib2_monitor_rules WHERE entity_type='album' AND entity_id=? AND provenance='new_release'", (rejected,))
        stats['auto_monitor_album_ids'] = selected_ids

        # Prune provider-only rows that vanished from the provider — but never
        # rows anyone wished for (a member's wish is a rule, not the column)
        # or that grew tracks/files since.
        if provider_result.is_complete:
            stale = conn.execute(
                """SELECT al.id FROM lib2_album_artists aa
                   JOIN lib2_albums al ON al.id = aa.album_id
                  WHERE aa.artist_id = ? AND al.origin = 'discography'
                    AND al.monitored = 0
                    AND NOT EXISTS (SELECT 1 FROM lib2_tracks t WHERE t.album_id = al.id)
                    AND NOT EXISTS (SELECT 1 FROM lib2_monitor_rules r
                                     WHERE r.entity_type = 'album' AND r.entity_id = al.id
                                       AND r.monitored = 1)""",
                (artist_id,),
            ).fetchall()
            # a release somebody marked as a favorite stays where the mark is
            stale = _without_starred(conn, stale)
            for row in stale:
                if row["id"] in seen_ids:
                    continue
                cursor.execute("DELETE FROM lib2_album_artists WHERE album_id=?", (row["id"],))
                cursor.execute("DELETE FROM lib2_albums WHERE id=?", (row["id"],))
                stats["removed"] += 1
        else:
            stats["prune_skipped"] = True
            logger.warning(
                "Discography snapshot for artist %s from %s is partial; "
                "stale-release pruning suppressed", artist_id, source)

        cursor.execute(
            "UPDATE lib2_artists SET discography_synced_at=CURRENT_TIMESTAMP WHERE id=?",
            (artist_id,))
        from core.library2.alias_filing import settle
        settle(conn, artist_id)  # an update credits the alias again (#2948)
        conn.commit()
    # perf25-04: releases that just appeared are not covered by the last
    # precache run.  Warm them (and the artist itself) in the background so the
    # discography view does not open on the cold artwork path.
    try:
        from core.settings import config_manager as settings_config
        from core.library2.artwork import schedule_missing_artwork
        schedule_missing_artwork(
            database, settings_config,
            [("artist", artist_id)] + [("album", album_id) for album_id in new_album_ids],
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("discography artwork warm-up skipped: %s", e)
    logger.info("Discography expand for artist %s: +%d new, %d enriched, -%d stale (source=%s)",
                artist_id, stats["added"], stats["enriched"], stats["removed"], stats["source"])
    return stats


def _without_starred(conn, rows: List[Any]) -> List[Any]:
    if not rows or not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='subsonic_stars'").fetchone():
        return rows
    starred = {int(r[0]) for r in conn.execute("SELECT item_id FROM subsonic_stars WHERE kind = 'al'")}
    return [row for row in rows if int(row["id"]) not in starred]


def _uncredited_track_ids(conn, album_id: int, track_ids: List[int]) -> set:
    """Tracks no monitored artist of this album is credited on (upstream
    c63800221: a tribute album, soundtrack or compilation must not make every
    other artist's track wanted). Aliases count as their canonical artist.
    Fails open: an album without a monitored artist, or a track without any
    credit, is never excluded."""
    if not track_ids:
        return set()
    watched = {row[0] for row in conn.execute(
        """SELECT COALESCE(ar.canonical_artist_id, ar.id) FROM lib2_artists ar
            WHERE ar.monitored = 1
              AND (ar.id = (SELECT primary_artist_id FROM lib2_albums WHERE id = ?)
                   OR ar.id IN (SELECT artist_id FROM lib2_album_artists WHERE album_id = ?))""",
        (album_id, album_id))}
    if not watched:
        return set()
    credits: Dict[int, set] = {}
    marks = ",".join("?" for _ in track_ids)
    for track_id, artist_id in conn.execute(
        f"""SELECT ta.track_id, COALESCE(ar.canonical_artist_id, ar.id)
              FROM lib2_track_artists ta JOIN lib2_artists ar ON ar.id = ta.artist_id
             WHERE ta.track_id IN ({marks})""", list(track_ids)):
        credits.setdefault(track_id, set()).add(artist_id)
    return {track_id for track_id, artists in credits.items() if not artists & watched}


def _track_content_excluded(
    track_title: str, album_title: str, filters: Dict[str, bool],
    *, requested: bool = False,
) -> bool:
    """True when ``track_title`` is a Live/Remix/Acoustic/Instrumental
    version the artist's watchlist settings don't opt into (review A3).
    Explicit params (not a closure) — this is called from inside a loop over
    an album's tracks and must not depend on loop-variable capture.

    The rules are the watchlist scanner's and Download Discography's, in one
    place (#2082): a live album is one rule, a live track on another release
    a second, and a release the person asked for (``requested``) is never
    kept out by what the release itself is."""
    from core.metadata.discography_filters import content_type_skip_reason

    return content_type_skip_reason(
        track_title, album_title, filters, requested=requested) is not None


def approve_release(db, config_manager, album_id: int, *, profile_id: int = 1,
                    requested: bool = False) -> int:
    """Put one catalogue release on ``profile_id``'s wishlist: monitor it, queue
    its tracklist and wish for its tracks. What Fix on a discography finding
    does, and what the back catalogue's auto add does without the click.
    Returns the tracks mirrored; raises LookupError when the album is gone.

    ``requested``: a person asked for this release (the Fix click). The
    edition preference and the release's own kind then never keep it out:
    asking for a live album with Live albums off wished for none of its
    tracks (#2082)."""
    from contextlib import closing as _closing

    from core.library2 import ADMIN_PROFILE_ID
    profile = int(profile_id or ADMIN_PROFILE_ID)
    with _closing(db._get_connection()) as conn:
        # third #1062 review P2D-6: the monitored column is the shared
        # library's (the admin's). an own library's approval is that
        # profile's album rule; setting the column made a failed tracklist
        # retry into the admin's wishlist and download into the shared library
        cursor = conn.execute(
            """UPDATE lib2_albums
                  SET monitored=CASE WHEN ? THEN 1 ELSE monitored END,
                      tracklist_status='pending',
                      tracklist_error=NULL, tracklist_retry_at=NULL,
                      updated_at=CURRENT_TIMESTAMP
                WHERE id=?""",
            (profile == ADMIN_PROFILE_ID, int(album_id)),
        )
        if cursor.rowcount == 0:
            raise LookupError("Library album no longer exists")
        if profile != ADMIN_PROFILE_ID:
            from core.library2.monitor_rules import PROVENANCE_USER, record_rule
            record_rule(conn, "album", int(album_id), True, PROVENANCE_USER, profile_id=profile)
        conn.commit()
    return auto_monitor_releases(db, config_manager, [int(album_id)],
                                 wishlist_profile_id=int(profile_id or 1),
                                 requested_ids={int(album_id)} if requested else None)


def auto_monitor_releases(db, config_manager, album_ids: List[int],
                          *, wishlist_profile_id: int = 1,
                          requested_ids: Optional[Iterable[int]] = None) -> int:
    """Make freshly discovered releases genuinely wanted.

    For each album: materialize its provider tracklist into real track rows,
    flip them monitored, and mirror them into the Wishlist (carrying the
    per-item quality profile). Shared by the discography-refresh endpoint and
    the periodic ``monitored_discography_refresh`` repair job so the
    monitor_new_items enforcement can't drift between the two.

    ``wishlist_profile_id`` is the legacy per-user wishlist scope (resolve it
    in request context — background threads have none). Returns the number of
    tracks mirrored. Never raises for individual albums.
    """
    from core.library2.completeness import resolve_tracklist

    from core.library2.edition_selection import select_automatic_album_ids
    # what a person asked for by name is not up to the edition preference
    requested_set = {int(a) for a in (requested_ids or ())}
    with closing(db._get_connection()) as selection_conn:
        selected = set(select_automatic_album_ids(
            selection_conn, [a for a in album_ids if int(a) not in requested_set],
            config_manager, profile_id=wishlist_profile_id))
        album_ids = [a for a in dict.fromkeys(int(a) for a in album_ids)
                     if a in requested_set or a in selected]
    mirrored = 0
    filters_cache: Dict[int, Dict[str, bool]] = {}
    with closing(db._get_connection()) as conn:
        # Batched once up front (not per-album inside the loop below): a
        # sweep over every monitored artist's releases can cover thousands
        # of albums, and title/primary_artist_id never change mid-loop.
        album_meta: Dict[int, Any] = {}
        unique_album_ids = list({int(a) for a in album_ids})
        for start in range(0, len(unique_album_ids), 900):
            chunk = unique_album_ids[start:start + 900]
            marks = ",".join("?" for _ in chunk)
            for row in conn.execute(
                f"SELECT id, title, primary_artist_id FROM lib2_albums "
                f"WHERE id IN ({marks})", chunk,
            ):
                album_meta[row["id"]] = row

        for album_id in album_ids:
            error = None
            try:
                tracks = resolve_tracklist(config_manager, conn, album_id)
            except Exception as e:  # noqa: BLE001
                tracks = None
                error = str(e) or e.__class__.__name__
            if not tracks:
                row = conn.execute(
                    "SELECT tracklist_attempts FROM lib2_albums WHERE id=?",
                    (album_id,),
                ).fetchone()
                if row is None:
                    continue
                attempts = int(row["tracklist_attempts"] or 0) + 1
                delay_minutes = min(
                    5 * (2 ** min(attempts - 1, 9)),
                    24 * 60,
                )
                retry_at = (
                    datetime.now(timezone.utc) + timedelta(minutes=delay_minutes)
                ).strftime("%Y-%m-%d %H:%M:%S")
                message = (error or "No metadata provider returned a tracklist")[:1000]
                conn.execute(
                    """UPDATE lib2_albums
                          SET tracklist_status='failed', tracklist_attempts=?,
                              tracklist_error=?, tracklist_retry_at=?,
                              updated_at=CURRENT_TIMESTAMP
                        WHERE id=?""",
                    (attempts, message, retry_at, album_id),
                )
                conn.commit()
                logger.warning(
                    "auto-monitor tracklist unavailable for album %s; retry %s at %s: %s",
                    album_id, attempts, retry_at, message,
                )
                continue
            conn.execute(
                """UPDATE lib2_albums
                      SET tracklist_status='ready', tracklist_attempts=0,
                          tracklist_error=NULL, tracklist_retry_at=NULL,
                          updated_at=CURRENT_TIMESTAMP
                    WHERE id=?""",
                (album_id,),
            )
            # Monitor provenance (audit P1-13): this album became wanted via
            # the "monitor new items" enforcement, not a user click. The track
            # flips are its cascade projection and stay rule-less — EXCEPT a
            # track the user already explicitly unmonitored (G8): a
            # rematerialize retry must not overturn that, same veto pattern
            # as the bulk monitor-toggle endpoint uses.
            from core.library2.monitor_rules import (
                PROVENANCE_NEW_RELEASE,
                explicitly_unmonitored_track_ids,
                record_rule,
            )
            album_tracks = conn.execute(
                "SELECT id, title FROM lib2_tracks WHERE album_id=?", (album_id,)).fetchall()
            album_track_ids = [r["id"] for r in album_tracks]
            vetoed = explicitly_unmonitored_track_ids(
                conn, album_track_ids, profile_id=wishlist_profile_id)

            # Content-type filters (review A3): a Live/Remix/Acoustic/
            # Instrumental track must not become wanted unless the artist's
            # watchlist settings opt in, same enforcement
            # core.watchlist_scanner._should_include_track used to apply
            # before the native discography path replaced it. Applied here
            # (not at album-insert time) so it also covers the materialize
            # retry path, and via the same "skip the monitored flip" veto
            # pattern used for explicitly-unmonitored tracks just above, so
            # the wanted projection excludes them the same way.
            album_row = album_meta.get(album_id)
            album_title = (album_row["title"] if album_row else "") or ""
            content_artist_id = album_row["primary_artist_id"] if album_row else None
            if content_artist_id is None:
                filters = dict(_CONTENT_FILTER_DEFAULTS)
            elif content_artist_id in filters_cache:
                filters = filters_cache[content_artist_id]
            else:
                filters = filters_cache[content_artist_id] = _artist_content_filters(
                    conn, content_artist_id, wishlist_profile_id)

            if not filters.get("include_other_artists", False):
                vetoed = set(vetoed) | _uncredited_track_ids(conn, album_id, album_track_ids)
            # a release the person asked for, by the click that got us here
            # (#2082). not read off the album's rule: the back catalogue's own
            # auto add writes a user rule for a member's library too
            asked_for = int(album_id) in requested_set
            auto_monitor_ids = [
                r["id"] for r in album_tracks
                if r["id"] not in vetoed
                and not _track_content_excluded(r["title"] or "", album_title, filters,
                                                requested=asked_for)
            ]
            from core.library2 import ADMIN_PROFILE_ID
            if int(wishlist_profile_id) == ADMIN_PROFILE_ID:
                if auto_monitor_ids:
                    marks = ",".join("?" for _ in auto_monitor_ids)
                    conn.execute(
                        f"UPDATE lib2_tracks SET monitored=1 WHERE id IN ({marks})",
                        auto_monitor_ids,
                    )
                # #2117: skipping the flip was not enough. the tracks were born
                # monitored off the album, and the album's new_release rule
                # made every one of them wanted, so a live album came down
                # with Live albums off. what the filters leave out gets a rule
                # saying so, unless the user picked or wished that track
                left_out = [t for t in album_track_ids
                            if t not in set(auto_monitor_ids)]
                if left_out:
                    marks = ",".join("?" for _ in left_out)
                    user_set = {r[0] for r in conn.execute(
                        f"SELECT entity_id FROM lib2_monitor_rules WHERE entity_type='track' "
                        f"AND profile_id=? AND provenance IN ('user_explicit','wishlist_import') "
                        f"AND entity_id IN ({marks})",
                        (ADMIN_PROFILE_ID, *left_out))}
                    left_out = [t for t in left_out if t not in user_set]
                if left_out:
                    marks = ",".join("?" for _ in left_out)
                    conn.execute(
                        f"UPDATE lib2_tracks SET monitored=0 WHERE id IN ({marks})", left_out)
                    for track_id in left_out:
                        record_rule(conn, "track", track_id, False, PROVENANCE_NEW_RELEASE,
                                    profile_id=ADMIN_PROFILE_ID)
            else:
                # P2D-6: lib2_tracks.monitored is the shared library's. another
                # profile's want is its own track rules, and what its filters
                # leave out is a rule too (the column flip's veto, per profile)
                marks = ",".join("?" for _ in album_track_ids) or "NULL"
                user_set = {r[0] for r in conn.execute(
                    f"SELECT entity_id FROM lib2_monitor_rules WHERE entity_type='track' "
                    f"AND profile_id=? AND provenance='user_explicit' AND entity_id IN ({marks})",
                    (int(wishlist_profile_id), *album_track_ids))}
                for track_id in album_track_ids:
                    if track_id in user_set:  # the user's own choice stands
                        continue
                    record_rule(conn, "track", track_id, track_id in auto_monitor_ids,
                                PROVENANCE_NEW_RELEASE, profile_id=wishlist_profile_id)
            explicit = conn.execute("SELECT 1 FROM lib2_monitor_rules WHERE entity_type='album' AND entity_id=? AND profile_id=? AND provenance='user_explicit'", (album_id, wishlist_profile_id)).fetchone()
            if not explicit:
                record_rule(conn, "album", album_id, True, PROVENANCE_NEW_RELEASE,
                            profile_id=wishlist_profile_id)
            # The freshly materialized tracks inherit the album's new_release
            # rule through the projection's album tier (audit §11.2).
            from core.library2.wanted import recompute_wanted_for_entity
            recompute_wanted_for_entity(conn, "album", album_id,
                                        profile_id=wishlist_profile_id)
            # Commit before mirroring: add_to_wishlist opens its own connection.
            conn.commit()
            track_ids = [r[0] for r in conn.execute(
                "SELECT id FROM lib2_tracks WHERE album_id=?", (album_id,))]
            if track_ids:
                from core.library2.wishlist_mirror import (
                    mirror_projected_tracks_wishlist,
                )
                mirrored += mirror_projected_tracks_wishlist(
                    db,
                    conn,
                    track_ids,
                    profile_id=wishlist_profile_id,
                )
    return mirrored


def repair_track_number_collisions(database, config_manager, artist_id: int) -> List[int]:
    """Re-resolve the tracklist of already-owned albums whose tracks collide
    on (disc_number, track_number) — the §16.3/§17.2 "SWAG" symptom.

    ``auto_monitor_releases`` (and its ``resolve_tracklist`` call, which carries
    the §16.3 title-healing fix) only ever runs for ``auto_monitor_album_ids``:
    newly discovered releases, or discography-origin rows stuck mid-materialize.
    An ``origin='library'`` album imported before the healing fix existed never
    appears in that list, so its corrupted track numbers never get a healing
    pass no matter how often "Update Discography" is clicked. This runs
    ``resolve_tracklist`` directly for such albums instead — deliberately NOT
    through ``auto_monitor_releases``, since that also force-monitors every
    track and stamps a "new_release" provenance rule, which would misrepresent
    why an already-owned album is monitored.
    """
    from core.library2.completeness import resolve_tracklist

    conn = database._get_connection()
    repaired: List[int] = []
    try:
        album_ids = [row["id"] for row in conn.execute(
            """SELECT al.id FROM lib2_albums al
                WHERE al.primary_artist_id=? AND al.origin='library'
                  AND EXISTS (
                      SELECT 1 FROM lib2_tracks t
                       WHERE t.album_id = al.id
                       GROUP BY COALESCE(t.disc_number, 1), t.track_number
                      HAVING COUNT(*) > 1
                  )
                ORDER BY al.id""",
            (artist_id,),
        ).fetchall()]
        if album_ids:
            # a row a moved file left behind shares its position with the row
            # that has the file now. that is not a numbering fault, it folds
            # (#2094), and only what still collides gets the tracklist pass
            from core.library2.dedup_repair import fold_leftover_rows
            if fold_leftover_rows(conn, album_ids)["leftover_tracks_folded"]:
                conn.commit()
                marks = ",".join("?" for _ in album_ids)
                album_ids = [row["id"] for row in conn.execute(
                    f"""SELECT al.id FROM lib2_albums al
                         WHERE al.id IN ({marks}) AND EXISTS (
                             SELECT 1 FROM lib2_tracks t WHERE t.album_id = al.id
                              GROUP BY COALESCE(t.disc_number, 1), t.track_number
                             HAVING COUNT(*) > 1)
                         ORDER BY al.id""", album_ids).fetchall()]
        for album_id in album_ids:
            try:
                if resolve_tracklist(config_manager, conn, album_id):
                    repaired.append(album_id)
            except Exception as e:  # noqa: BLE001
                logger.warning(
                    "Track-number collision repair failed for album %s: %s",
                    album_id, e)
    finally:
        conn.close()
    return repaired


def repair_incomplete_library_tracklists(
    database, config_manager, artist_id: int,
) -> List[int]:
    """Materialize canonical rows for underfilled imported releases.

    Discography refresh first raises a stale imported expectation from the
    provider catalog.  This second pass then resolves any library release whose
    persisted rows are still fewer than that expectation.  It intentionally
    calls ``resolve_tracklist`` directly: browsing repair must not auto-monitor
    the missing tracks or stamp a ``new_release`` rule.
    """
    from core.library2.completeness import resolve_tracklist

    conn = database._get_connection()
    repaired: List[int] = []
    try:
        album_ids = [row["id"] for row in conn.execute(
            """SELECT DISTINCT al.id
                  FROM lib2_album_artists aa
                  JOIN lib2_albums al ON al.id=aa.album_id
                 WHERE aa.artist_id=?
                   AND COALESCE(al.origin,'library')='library'
                   AND MAX(COALESCE(al.expected_track_count, 0),
                           COALESCE(al.track_count, 0)) >
                       (SELECT COUNT(*) FROM lib2_tracks t WHERE t.album_id=al.id)
                 ORDER BY al.id""",
            (artist_id,),
        ).fetchall()]
        for album_id in album_ids:
            try:
                if resolve_tracklist(config_manager, conn, album_id):
                    repaired.append(album_id)
            except Exception as e:  # noqa: BLE001
                logger.warning(
                    "Incomplete library tracklist repair failed for album %s: %s",
                    album_id, e,
                )
    finally:
        conn.close()
    return repaired


def _owner_retry_albums(database, artist_id: int) -> Dict[int, List[int]]:
    """{profile: album ids} for this artist's releases another profile
    approved whose tracklist is still pending or failed and due"""
    out: Dict[int, List[int]] = {}
    try:
        with closing(database._get_connection()) as conn:
            for album_id, profile in conn.execute(
                    """SELECT DISTINCT al.id, r.profile_id
                         FROM lib2_albums al
                         JOIN lib2_monitor_rules r
                           ON r.entity_type='album' AND r.entity_id=al.id
                          AND r.monitored=1 AND r.profile_id<>1
                        WHERE al.id IN (SELECT album_id FROM lib2_album_artists WHERE artist_id=?
                                        UNION SELECT id FROM lib2_albums WHERE primary_artist_id=?)
                          AND al.origin='discography'
                          AND (al.tracklist_status='pending'
                               OR (al.tracklist_status='failed' AND (
                                   al.tracklist_retry_at IS NULL
                                   OR al.tracklist_retry_at <= CURRENT_TIMESTAMP))
                               OR (al.tracklist_status='idle' AND NOT EXISTS (
                                   SELECT 1 FROM lib2_tracks t WHERE t.album_id=al.id)))
                        ORDER BY al.id""", (int(artist_id), int(artist_id))):
                out.setdefault(int(profile), []).append(int(album_id))
    except Exception as exc:  # noqa: BLE001 - the next sweep retries
        logger.debug("owner retry lookup failed for artist %s: %s", artist_id, exc)
    return out


def _refresh_one_artist(
    database, artist_id: int, config_manager, *, wishlist_profile_id: int,
    auto_monitor: bool = True,
) -> tuple[Dict[str, Any], int]:
    """The original single-artist refresh sequence, unchanged: one lock held
    across fetch + auto-monitor + track-number-collision repair."""
    with _sync_lock(database, artist_id):
        stats = _expand_artist_discography(
            database, artist_id, defer_auto_monitor=not auto_monitor,
            filter_profile_id=wishlist_profile_id)
        album_ids = stats.get("auto_monitor_album_ids") or []
        mirrored = 0
        if album_ids and auto_monitor:
            mirrored = auto_monitor_releases(
                database,
                config_manager,
                album_ids,
                wishlist_profile_id=wishlist_profile_id,
            )
        if auto_monitor:
            # P2D-6: an own library's approved release whose tracklist failed
            # retries for that library, not the admin's
            for profile, owner_ids in _owner_retry_albums(database, artist_id).items():
                mirrored += auto_monitor_releases(database, config_manager, owner_ids,
                                                  wishlist_profile_id=profile)
        stats["repaired_track_number_collisions"] = repair_track_number_collisions(
            database, config_manager, artist_id)
        stats["repaired_incomplete_tracklists"] = repair_incomplete_library_tracklists(
            database, config_manager, artist_id)
        return stats, mirrored


def refresh_artist_discography(
    database,
    artist_id: int,
    config_manager,
    *,
    wishlist_profile_id: int = 1,
    auto_monitor: bool = True,
) -> tuple[Dict[str, Any], int]:
    """Run snapshot refresh and its auto-monitor side effects as one sequence.

    §40: a standalone artist runs the exact single-artist sequence as before
    (same lock scope, same return shape). A linked alias group (docs §24)
    fans out — every member runs its own unchanged refresh sequence (fetch +
    auto-monitor + track-number-collision repair), and the results are
    aggregated the same way ``expand_artist_discography`` does.
    """
    members = _resolve_group(database, artist_id)
    if len(members) == 1:
        return _refresh_one_artist(
            database, artist_id, config_manager,
            wishlist_profile_id=wishlist_profile_id, auto_monitor=auto_monitor)

    per_member: Dict[int, Dict[str, Any]] = {}
    total_mirrored = 0
    total_repaired: List[int] = []
    for member_id in members:
        try:
            member_stats, member_mirrored = _refresh_one_artist(
                database, member_id, config_manager,
                wishlist_profile_id=wishlist_profile_id, auto_monitor=auto_monitor)
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "Alias-group discography refresh failed for artist %s "
                "(group requested via %s): %s", member_id, artist_id, e)
            member_stats, member_mirrored = {
                "added": 0, "enriched": 0, "removed": 0, "total": 0,
                "auto_monitor_album_ids": [], "repaired_track_number_collisions": [],
                "error": str(e),
            }, 0
        per_member[member_id] = member_stats
        total_mirrored += member_mirrored
        total_repaired.extend(member_stats.get("repaired_track_number_collisions") or [])

    stats = _aggregate_group_stats(artist_id, per_member)
    stats["repaired_track_number_collisions"] = total_repaired
    return stats, total_mirrored


__all__ = [
    "approve_release",
    "auto_monitor_releases",
    "expand_artist_discography",
    "player_listing_due",
    "refresh_artist_discography",
]
