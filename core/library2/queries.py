"""Read queries for the Library v2 API.

All functions take an open sqlite3 connection (``row_factory = sqlite3.Row``) and
return plain dicts/lists ready to serialize. Roll-up counts go through the
``lib2_album_artists`` / ``lib2_track_artists`` junctions so a release or track that
credits multiple artists is counted under *each* of them (a song by two artists
shows under both, but is stored once).
"""

from __future__ import annotations

import json
import os
import sqlite3
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .metadata_overrides import project_metadata, project_metadata_many
from .paths import library_relative_path
from .sql_util import (
    intent_profile_id, library_member_sql, monitored_sql, owner_clause, pick, scoped_monitored,
    scope_visibility_sql,
)
from .status import compute_metadata_gaps, file_status, metadata_scan_status, quality_tier, _coerce_tags
from .track_files import primary_order
from utils.logging_config import get_logger

def _alpha_key(column: str) -> str:
    """Upstream's A-Z key (33da6be49): leading punctuation is skipped, so
    '"Weird Al" Yankovic' files under W and '*NSYNC' under N. One definition,
    shared with the compatibility API in ``database/music_database.py``."""
    from database.music_database import _library_sort_key_sql

    return _library_sort_key_sql(column)


def _media_server_sources_many(conn, entity_type: str, entity_ids: List[int]
                               ) -> Dict[int, List[str]]:
    """Positive Plex/Jellyfin/Navidrome recognitions for API projections."""
    ids = sorted({int(value) for value in entity_ids if value is not None})
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    if entity_type == "artist":
        rows = conn.execute(
            f"""SELECT COALESCE(a.canonical_artist_id,a.id) AS entity_id,
                       m.server_source
                  FROM lib2_media_server_mappings m
                  JOIN lib2_artists a ON a.id=m.entity_id
                 WHERE m.entity_type='artist'
                   AND COALESCE(a.canonical_artist_id,a.id) IN ({marks})
                   AND m.match_status='recognized'
                 GROUP BY COALESCE(a.canonical_artist_id,a.id),m.server_source
                 ORDER BY m.server_source""",
            ids,
        ).fetchall()
    else:
        rows = conn.execute(
            f"""SELECT entity_id,server_source
                  FROM lib2_media_server_mappings
                 WHERE entity_type=? AND entity_id IN ({marks})
                   AND match_status='recognized'
                 GROUP BY entity_id,server_source ORDER BY server_source""",
            [entity_type, *ids],
        ).fetchall()
    result = {entity_id: [] for entity_id in ids}
    for row in rows:
        result.setdefault(int(row[0]), []).append(str(row[1]))
    return result


def _json_dict(raw: Any) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {}
    except (ValueError, TypeError):
        return {}


def _quality_profile_dict(row: Any) -> Optional[Dict[str, Any]]:
    """Shape an app-wide ``quality_profiles`` row for the Library v2 UI."""
    if row is None:
        return None
    keys = set(row.keys())

    def _ranked(raw: Any) -> List[Any]:
        try:
            val = json.loads(raw) if isinstance(raw, str) else (raw or [])
            return val if isinstance(val, list) else []
        except (ValueError, TypeError):
            return []

    return {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"] if "description" in keys else None,
        "upgrade_policy": row["upgrade_policy"] or "acceptable",
        "upgrade_cutoff_index": int(row["upgrade_cutoff_index"] or 0) if "upgrade_cutoff_index" in keys else 0,
        "ranked_targets": _ranked(row["ranked_targets"] if "ranked_targets" in keys else None),
        "repair_job_id": row["repair_job_id"] if "repair_job_id" in keys else "quality_upgrade",
        "repair_settings": _json_dict(row["repair_settings"] if "repair_settings" in keys else None),
        "is_default": bool(row["is_default"]),
    }


def _quality_profile_assignment(conn: Any, entity: str, entity_id: int) -> Dict[str, Any]:
    """Shared API projection for §52.2 effective-profile provenance."""
    from core.library2.profile_lookup import effective_quality_profile

    return effective_quality_profile(conn, entity, int(entity_id))


def _json_list(raw: Any) -> List[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        val = json.loads(raw)
        return val if isinstance(val, list) else []
    except (ValueError, TypeError):
        return []


def _artist_about(row: Any) -> Dict[str, Any]:
    """the artist page's bio/tags/numbers with their sources (artist_about)."""
    from .artist_about import resolve_artist_about
    return resolve_artist_about(row["enrichment"] if "enrichment" in row.keys() else None)


def _artist_provider_ids(row: Any) -> Dict[str, str]:
    """Every qualified provider id stored on an artist row (guide §2.5): the
    dedicated ``spotify_id`` column plus the ``external_ids`` namespaces."""
    from core.library2.provider_ids import parse_external_ids
    ids = parse_external_ids(row["external_ids"] if "external_ids" in row.keys() else None)
    if row["spotify_id"]:
        ids.setdefault("spotify", str(row["spotify_id"]))
    # Both promoted columns, not just Spotify: an MBID written by the importer
    # lives only in the column, and a reader that missed it (the ported
    # Concerts section asks setlist.fm by MBID) sees an artist with no
    # MusicBrainz identity at all.
    if "musicbrainz_id" in row.keys() and row["musicbrainz_id"]:
        ids.setdefault("musicbrainz", str(row["musicbrainz_id"]))
    return ids


def legacy_api_artists_page(conn, *, search_query: str = "", letter: str = "all",
                            page: int = 1, limit: int = 75,
                            watchlist_filter: str = "all", source_filter: str = "",
                            profile_id: int = 1, quality_filter: str = "",
                            sort: str = "name") -> Dict[str, Any]:
    """Historical response adapter; only this shape uses legacy back-references."""
    from .artist_reader import read_artist_page, artist_pagination
    from .provider_ids import parse_external_ids

    rows, total_count = read_artist_page(
        conn, search=search_query, letter=letter, page=page, limit=limit,
        watchlist_filter=watchlist_filter, source_filter=source_filter,
        profile_id=profile_id, quality_filter=quality_filter, sort=sort,
        include_size=False, require_legacy_id=True)
    projected = project_metadata_many(
        conn, entity_type="artist",
        provider_fields={int(row["id"]): dict(row) for row in rows})
    artists: List[Dict[str, Any]] = []
    for row in rows:
        effective, _ = projected[int(row["id"])]
        ids = parse_external_ids(row["external_ids"])
        if row["spotify_id"]:
            ids.setdefault("spotify", str(row["spotify_id"]))
        if row["musicbrainz_id"]:
            ids.setdefault("musicbrainz", str(row["musicbrainz_id"]))
        artists.append({
            "id": row["legacy_artist_id"],
            "lib2_artist_id": row["id"],
            "name": effective["name"],
            "image_url": effective["image_url"],
            "genres": _json_list(effective["genres"]),
            "musicbrainz_id": ids.get("musicbrainz"),
            "spotify_artist_id": ids.get("spotify"),
            "itunes_artist_id": ids.get("itunes"),
            "deezer_id": ids.get("deezer"),
            "audiodb_id": ids.get("audiodb"),
            "discogs_id": ids.get("discogs"),
            "lastfm_url": ids.get("lastfm"),
            "genius_url": ids.get("genius"),
            "tidal_id": ids.get("tidal"),
            "qobuz_id": ids.get("qobuz"),
            # The column is where the SoulID worker writes (docs §50.4.4.12).
            # The two external_ids keys stay as fallbacks: `soul` is what the
            # typed-metadata converter emits for an importer-supplied id, and a
            # row that only ever passed through it has nothing in the column.
            "soul_id": row["soul_id"] or ids.get("soulid") or ids.get("soul"),
            "amazon_id": ids.get("amazon"),
            "album_count": int((row["album_count"] or 0) + (row["single_count"] or 0)),
            "track_count": int(row["track_count"] or 0),
            # Not `row["monitored"]`: that is the admin's global lib2 intent,
            # and telling a guest profile it owns the admin's monitoring is the
            # regression this reproduces the legacy meaning to avoid.
            "is_watched": row["is_watched"],
        })

    return {"artists": artists, "pagination": artist_pagination(page, limit, total_count)}


def find_artists_by_name(conn, name: str, *, limit: int = 5) -> List[Dict[str, Any]]:
    """Name lookup for non-UI consumers, with the two fields they need.

    The metadata-update worker pushes genres into Plex/Jellyfin and uses a
    stored Spotify id to skip a provider search. It read those from the legacy
    ``artists`` row through ``MusicDatabase.search_artists`` /
    ``api_get_artist``; both fields exist on the lib2 row.

    Deliberately not ``list_artists``: that one carries the artist page's whole
    roll-up — album/single/track counts, quality-profile resolution and a
    window function over every file for the size column. A worker asking "do we
    know this name?" should not pay for any of it.

    The filter matches the stored name and overrides are projected afterwards,
    exactly as ``list_artists`` does. Alias members are folded away (§40) so a
    caller cannot push the same genres twice.
    """
    text = str(name or "").strip()
    if not text:
        return []
    rows = conn.execute(
        """
        SELECT id, name, genres, spotify_id, musicbrainz_id, external_ids
          FROM lib2_artists
         WHERE canonical_artist_id IS NULL AND name LIKE :pattern
         ORDER BY LENGTH(name), name
         LIMIT :limit
        """,
        {"pattern": f"%{text}%", "limit": max(1, min(int(limit), 50))},
    ).fetchall()
    projected = project_metadata_many(
        conn,
        entity_type="artist",
        provider_fields={int(row["id"]): dict(row) for row in rows},
    )
    found = []
    for row in rows:
        effective, _overrides = projected[int(row["id"])]
        found.append({
            "id": row["id"],
            "name": effective["name"],
            "genres": _json_list(effective["genres"]),
            "spotify_id": _artist_provider_ids(row).get("spotify"),
            # the ids that tie artwork to this artist (#1957)
            "musicbrainz_id": _artist_provider_ids(row).get("musicbrainz"),
            "deezer_id": _artist_provider_ids(row).get("deezer"),
        })
    return found


def _scoped_flag(conn, entity: str, row) -> bool:
    """A row's monitored flag as this library sees it (see ``monitored_sql``),
    for rows read with ``SELECT *``."""
    if not row:
        return False
    override = scoped_monitored(conn, entity, [row["id"]])
    if override is None:
        return bool(row["monitored"])
    return override.get(int(row["id"]), False)


def _provider_ids(row: Mapping[str, Any]) -> Dict[str, str]:
    """The provider ids a list row holds, for the card's badges: the
    external_ids blob plus the spotify and musicbrainz columns."""
    keys = set(row.keys()) if hasattr(row, "keys") else set()
    ids: Dict[str, str] = {}
    try:
        raw = json.loads(row["external_ids"] or "{}") if "external_ids" in keys else {}
    except (TypeError, ValueError):
        raw = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if value not in (None, "") and not isinstance(value, (dict, list)):
                ids[str(key).lower()] = str(value)
    for key in ("spotify", "musicbrainz"):
        value = row[f"{key}_id"] if f"{key}_id" in keys else None
        if value:
            ids[key] = str(value)
    return ids


def wanted_missing_counts(conn, artist_ids: List[int], *, profile_id: int = 1) -> Dict[int, int]:
    """{artist_id: songs still wanted with no file here}, for one page of
    artists. from the artists down (albums, tracks, then the wanted row by its
    key), so a big library only pays for the page"""
    ids = sorted({int(a) for a in artist_ids or ()})
    if not ids:
        return {}
    try:
        # CROSS JOIN pins the order: left to itself sqlite started from every
        # wanted row of the profile (360k on a big library, 4s a page)
        rows = conn.execute(
            """SELECT al.primary_artist_id, COUNT(DISTINCT t.id)
                 FROM json_each(?2) page
                 CROSS JOIN lib2_albums al ON al.primary_artist_id = page.value
                 CROSS JOIN lib2_tracks t ON t.album_id = al.id
                 CROSS JOIN lib2_wanted_tracks w
                         ON w.profile_id = ?1 AND w.track_id = t.id AND w.wanted = 1
                WHERE NOT EXISTS (
                      SELECT 1 FROM lib2_track_files f
                       WHERE f.track_id = t.id
                         AND COALESCE(f.file_state, 'active') NOT IN ('missing_confirmed', 'deleted'))
                GROUP BY al.primary_artist_id""",
            (int(profile_id), json.dumps(ids))).fetchall()
    except Exception as exc:  # noqa: BLE001 - no projection yet: nothing is counted as wanted
        logger.debug("wanted missing counts unavailable: %s", exc)
        return {}
    return {int(a): int(n) for a, n in rows}


def list_artists(conn, *, search: str = "", sort: str = "name", monitored: str = "all",
                 page: int = 1, limit: int = 75, include_size: bool = True,
                 letter: str = "all", watchlist_filter: str = "all",
                 source_filter: str = "", quality_filter: str = "",
                 profile_id: int = 1,
                 include_upgradable: bool = False,
                 review_filter: str = "",
                 direction: str = "",
                 completeness: Dict[str, Any] | None = None,
                 credit: str = "",
                 hide_explicit: bool = False) -> Tuple[List[Dict[str, Any]], int]:
    """Library-v2 display adapter over the shared artist page reader.

    include_upgradable adds each card's "could be better" count, judged by
    the same live evaluator as the upgradable filter, for this page only."""
    from .artist_completeness import completion_state
    from .artist_reader import read_artist_page, upgradable_track_counts

    rows, total = read_artist_page(
        conn, search=search, sort=sort, monitored=monitored, page=page,
        limit=limit, include_size=include_size, letter=letter,
        watchlist_filter=watchlist_filter, source_filter=source_filter,
        quality_filter=quality_filter, profile_id=profile_id,
        review_filter=review_filter, direction=direction,
        completeness=completeness, credit=credit, collection=True,
        hide_explicit=hide_explicit)
    projected = project_metadata_many(
        conn,
        entity_type="artist",
        provider_fields={int(row["id"]): dict(row) for row in rows},
    )
    media_sources = _media_server_sources_many(
        conn, "artist", [int(row["id"]) for row in rows])
    upgradable: Dict[int, int] = {}
    if include_upgradable and rows:
        page_ids = [int(row["id"]) for row in rows]
        upgradable = upgradable_track_counts(
            conn, "a.id IN (SELECT value FROM json_each(:page_artist_ids))",
            {"page_artist_ids": json.dumps(page_ids)})
    wanted_missing = wanted_missing_counts(conn, [int(row["id"]) for row in rows], profile_id=profile_id)
    artists = []
    for r in rows:
        effective, overrides = projected[int(r["id"])]
        track_count = r["track_count"] or 0
        present = r["track_files_present"] or 0
        artists.append({
            "id": r["id"],
            "name": effective["name"],
            "image_url": effective["image_url"],
            "genres": _json_list(effective["genres"]),
            "monitored": bool(r["monitored"]),
            "monitor_new_items": r["monitor_new_items"],
            "quality_profile_id": r["quality_profile_id"],
            "quality_profile_source": (
                "artist" if bool(r["quality_profile_explicit"]) else "global"
            ),
            "quality_profile_source_id": (
                r["id"] if bool(r["quality_profile_explicit"]) else None
            ),
            "quality_profile_explicit": bool(r["quality_profile_explicit"]),
            "added_at": r["added_at"],
            "album_count": r["album_count"] or 0,
            "single_count": r["single_count"] or 0,
            "track_count": track_count,
            "tracks_present": present,
            "tracks_missing": max(0, track_count - present),
            # the songs you still want and don't have: what the card shows. a
            # song you un-hearted (deleted on purpose, a bonus track you never
            # wanted) isn't a gap to fill
            "tracks_wanted_missing": wanted_missing.get(int(r["id"]), 0),
            # #2106: releases of unknown size, and what that makes the artist
            "unverified_albums": r["unverified_albums"] or 0,
            "completion": completion_state(track_count, present, r["unverified_albums"] or 0),
            # what the count is against: the Watchlist artist's collection
            # settings (missing ones are in Wanted), or the albums you have
            # (missing ones are on the artist's page)
            "completeness_basis": "watchlist" if r["completeness_watched"] else "albums",
            "total_size_bytes": r["total_size_bytes"] or 0,
            "media_server_sources": media_sources.get(int(r["id"]), []),
            "user_overrides": overrides,
            "provider_ids": _provider_ids(r),
            **({"upgradable_count": upgradable.get(int(r["id"]), 0)}
               if include_upgradable else {}),
        })
    return artists, total


_ALBUM_SORTS = {
    "title": _alpha_key("al.title") + ", al.title COLLATE NOCASE",
    "year_desc": "COALESCE(al.year, 0) = 0, al.year DESC, al.title COLLATE NOCASE",
    "year_asc": "COALESCE(al.year, 0) = 0, al.year ASC, al.title COLLATE NOCASE",
    "added": "al.added_at DESC",
}
# the player's "Year" pill asks for plain year: newest first, like year_desc
_ALBUM_SORTS["year"] = _ALBUM_SORTS["year_desc"]


def _source_has_albums(source: str) -> bool:
    """Whether a provider's ids are kept on albums at all. A provider the
    match table doesn't list is filtered as before."""
    from .match_status import SERVICES
    for name, _label, entity_types in SERVICES:
        if name == source:
            return "album" in entity_types
    return True


# the album grid's sorts, written the way an index can hand them back in
# order: a page is then read off the index instead of sorting every release
# (review 5 perf). built with the songs sort indexes, off the startup path
ALBUM_SORT_INDEXES = {
    "idx_lib2_albums_alpha_order":
        "lib2_albums({key}, title COLLATE NOCASE, id)",
    "idx_lib2_albums_year_desc_order":
        "lib2_albums(COALESCE(year, 0) = 0, year DESC, title COLLATE NOCASE, id)",
    "idx_lib2_albums_year_asc_order":
        "lib2_albums(COALESCE(year, 0) = 0, year, title COLLATE NOCASE, id)",
    "idx_lib2_albums_added_order": "lib2_albums(added_at DESC, id)",
    # not a sort: a genre page reads every release's genres and artist
    "idx_lib2_albums_genre": "lib2_albums(primary_artist_id, genres)",
    # nor this: the few files that are gone, which the count of formats takes off
    "idx_lib2_track_files_gone":
        "lib2_track_files(path) WHERE COALESCE(file_state, 'active') <> 'active'",
}


def _album_membership(conn) -> str:
    """The releases the album grid lists, as a WHERE body on ``al``: a live
    file, or monitoring intent on the release or one of its tracks, inside
    what this scope may see."""
    from core.library2.sql_util import intent_profile_id, owned_sql
    clauses = [f"({owned_sql('album', 'al')} OR {monitored_sql('album', 'al')}=1 OR EXISTS ("
               "SELECT 1 FROM lib2_tracks wt JOIN lib2_wanted_tracks ww ON ww.track_id=wt.id "
               f"AND ww.profile_id={intent_profile_id()} AND ww.wanted=1 WHERE wt.album_id=al.id))"]
    visible = scope_visibility_sql("album", "al")
    if visible:
        clauses.append(visible)
    return " AND ".join(clauses)


def _genre_sql(row: str, genre: str) -> str:
    """``row``'s genres hold ``:genre``. a plain word is looked for in the text
    first, most lists don't have it and needn't be taken apart"""
    exact = (f"EXISTS (SELECT 1 FROM json_each({row}.genres) gg"
             " WHERE LOWER(gg.value) = :genre)")
    # json writes these another way than they're read (a quote, an accent)
    plain = genre.isascii() and genre.isprintable() and not set(genre) & set('"\\/')
    return f"INSTR(LOWER({row}.genres), :genre) AND {exact}" if plain and genre else exact


def _album_page_ids(conn, members: set, order: str, offset: int, limit: int) -> List[int]:
    """One page of ``members`` in ``order``, read off the sort index a batch at
    a time and checked against the set in Python. Without a filter nearly every
    release is one, so the first batch is usually the page."""
    want = min(offset + limit, len(members))
    if offset >= want:
        return []
    found: List[int] = []
    skip, batch = 0, max(want, 100)
    while len(found) < want:
        rows = [r[0] for r in conn.execute(
            f"SELECT al.id FROM lib2_albums al ORDER BY {order}, al.id LIMIT ? OFFSET ?",
            (batch, skip))]
        found.extend(i for i in rows if i in members)
        if len(rows) < batch:
            break
        skip += batch
        batch *= 2
    return found[offset:want]


def list_albums(conn, *, search: str = "", sort: str = "title", monitored: str = "all",
                page: int = 1, limit: int = 75, letter: str = "all",
                source_filter: str = "",
                review_filter: str = "", genre: str = "",
                label: str = "", holiday: str = "",
                hide_explicit: bool = False) -> Tuple[List[Dict[str, Any]], int]:
    """The whole library by release (upstream's album browse, A07).

    The releases the artist list counts -- a library row, or one this library
    monitors -- in the caller's library, newest-first or by title or year.
    Unknown years sort last either way. ``review_filter`` is the padlock
    (#2223): 'reviewed' keeps the locked releases, 'unreviewed' the rest.
    """
    page = max(1, int(page))
    limit = max(1, min(int(limit), 500))
    album_monitored = monitored_sql("album", "al")
    # Same membership as the artist list: a live file, or monitoring intent on
    # the release or one of its tracks. An empty release a cleared wish left
    # behind is not part of the library any more.
    from core.library2.sql_util import intent_profile_id
    membership = _album_membership(conn)
    filters: List[str] = []
    params: Dict[str, Any] = {}
    if search:
        escaped = (str(search).replace("\\", "\\\\")
                   .replace("%", "\\%").replace("_", "\\_"))
        params["like"] = f"%{escaped}%"
        filters.append("(al.title LIKE :like ESCAPE '\\'"
                       " OR ar.name LIKE :like ESCAPE '\\')")
    if monitored == "monitored":
        filters.append(f"{album_monitored} = 1")
    elif monitored == "unmonitored":
        filters.append(f"{album_monitored} = 0")
    if genre:
        # the player's genre pages: the release's own genres, else its artist's.
        # the artists are looked up once, not again for every release, and
        # idx_lib2_albums_genre hands both columns over without the rows
        params["genre"] = str(genre).strip().lower()[:80]
        filters.append(f"(al.primary_artist_id IN (SELECT ga.id FROM lib2_artists ga"
                       f" WHERE {_genre_sql('ga', params['genre'])})"
                       f" OR ({_genre_sql('al', params['genre'])}))")
    if label:
        # the player's label pages: releases on that label
        params["label"] = str(label).strip().lower()[:120]
        filters.append("LOWER(COALESCE(al.label, '')) = :label")
    if letter and letter != "all":
        # the alphabet bar, by the album's title, same rule as the artists
        from database.music_database import _library_stripped_sql
        stripped = _library_stripped_sql("al.title")
        if letter == "#":
            filters.append(f"SUBSTR(UPPER({stripped}),1,1) NOT GLOB '[A-Z]'")
        else:
            filters.append(f"UPPER(SUBSTR({stripped},1,1)) = UPPER(:letter)")
            params["letter"] = str(letter)[:1]
    from .provider_ids import normalize_provider_name
    source = normalize_provider_name(str(source_filter or "").lstrip("!"))
    if source and not _source_has_albums(source):
        # an artist-only provider (genius) carried over from the Artists view:
        # albums never hold its id, so the filter would empty the grid (3.6.1
        # left it out)
        source = ""
    if source:
        # has / has no id from one provider; a leading ! means has none
        parts = [f"COALESCE(json_extract(al.external_ids, '$.{source}'),'') <> ''"]
        if source in ("spotify", "musicbrainz"):
            parts.append(f"COALESCE(al.{source}_id,'') <> ''")
        predicate = "(" + " OR ".join(parts) + ")"
        filters.append(f"NOT {predicate}" if str(source_filter).startswith("!") else predicate)
    # #2223: locked or not. a lock row is the lock (no scopes left deletes
    # it). locked goes from the locks outward, there are few of them; not
    # locked is one primary-key probe per release
    if review_filter == "reviewed":
        filters.append("al.id IN (SELECT rlk.entity_id FROM lib2_entity_locks rlk"
                       " WHERE rlk.entity_type='album')")
    elif review_filter == "unreviewed":
        filters.append("NOT EXISTS (SELECT 1 FROM lib2_entity_locks rlk"
                       " WHERE rlk.entity_type='album' AND rlk.entity_id=al.id)")
    if holiday in ("only", "hide"):
        # #2332: holiday music, found by core/holiday_music.py (genres,
        # titles and the hand flags), in or out
        from core.holiday_music import holiday_album_ids
        params["holiday_ids"] = json.dumps(holiday_album_ids())
        filters.append(("" if holiday == "only" else "NOT ")
                       + "(al.id IN (SELECT value FROM json_each(:holiday_ids)))")
    if hide_explicit:
        # before the page is cut and counted, like the songs (#3233)
        from core.subsonic.library import _has_overrides, album_explicit_sql
        filters.append(f"NOT {album_explicit_sql('al', _has_overrides(conn))}")
    order = _ALBUM_SORTS.get(sort, _ALBUM_SORTS["title"])
    offset = (page - 1) * limit
    joined = ("FROM lib2_albums al LEFT JOIN lib2_artists ar"
              " ON ar.id = al.primary_artist_id")
    # membership walks every release (~0.7 s on a 71k-release library), and
    # the count and the page each walked it. the member ids are kept until a
    # table they come from changes (core.library2.member_version), so a page
    # is a count of that list and a walk down the sort index (review 5 perf)
    from core.library2.member_version import cached_member_ids
    member_ids = cached_member_ids(conn, f"SELECT al.id FROM lib2_albums al WHERE {membership}")
    if member_ids is not None:
        members = set(member_ids)
        # the artist join only when a filter reads it, so the walk stays on
        # the album index
        frm = joined if search else "FROM lib2_albums al"
        where = " AND ".join(filters)
        if where:
            members &= {r[0] for r in conn.execute(f"SELECT al.id {frm} WHERE {where}", params)}
        total = len(members)
        # what the filters left is known now: the page is a walk down the index
        # and doesn't ask them again
        page_ids = _album_page_ids(conn, members, order, offset, limit)
        page_sql = (f"SELECT al.id, al.title, al.album_type, al.year, al.image_url, al.added_at,"
                    f" al.spotify_id, al.musicbrainz_id, al.external_ids,"
                    f" {album_monitored} AS monitored,"
                    f" COALESCE(ar.canonical_artist_id, ar.id) AS artist_id,"
                    f" ar.name AS artist_name {joined}"
                    f" WHERE al.id IN (SELECT value FROM json_each(:page_ids))")
        page_params: Dict[str, Any] = {"page_ids": json.dumps(page_ids)}
    else:
        # no counter (a database without it): membership in the query, as before
        base = f"{joined} WHERE " + " AND ".join([membership, *filters])
        total = conn.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
        page_ids = None
        page_sql = (f"SELECT al.id, al.title, al.album_type, al.year, al.image_url, al.added_at,"
                    f" al.spotify_id, al.musicbrainz_id, al.external_ids,"
                    f" {album_monitored} AS monitored,"
                    f" COALESCE(ar.canonical_artist_id, ar.id) AS artist_id,"
                    f" ar.name AS artist_name {base}"
                    f" ORDER BY {order}, al.id LIMIT :limit OFFSET :offset")
        page_params = {**params, "limit": limit, "offset": offset}
    track_monitored = monitored_sql("track", "t")
    tf_owner = owner_clause(column="tf.owner_profile_id")
    rows = conn.execute(
        f"""
        WITH page_albums AS MATERIALIZED ({page_sql}),
        stats AS (
            SELECT t.album_id,
                   COUNT(DISTINCT CASE
                       WHEN COALESCE(w.wanted, {track_monitored})=1
                         -- a file the user deleted is no longer part of the total
                         OR (tf.id IS NOT NULL AND COALESCE(tf.file_state, 'active') <> 'deleted')
                       THEN t.id END) AS track_count,
                   COUNT(DISTINCT CASE
                       WHEN tf.id IS NOT NULL
                        AND COALESCE(tf.file_state, 'active')
                            NOT IN ('missing_confirmed','deleted')
                       THEN t.id END) AS tracks_present
              FROM page_albums pa
              CROSS JOIN lib2_tracks t ON t.album_id = pa.id
              LEFT JOIN lib2_wanted_tracks w
                     ON w.track_id = t.id AND w.profile_id = {intent_profile_id()}
              LEFT JOIN lib2_track_files tf ON tf.track_id = t.id{tf_owner}
             GROUP BY t.album_id
        )
        SELECT pa.*, COALESCE(s.track_count, 0) AS track_count,
               COALESCE(s.tracks_present, 0) AS tracks_present
          FROM page_albums pa LEFT JOIN stats s ON s.album_id = pa.id
        """,
        page_params,
    ).fetchall()
    if page_ids is not None:
        position = {album_id: n for n, album_id in enumerate(page_ids)}
        rows = sorted(rows, key=lambda r: position[r["id"]])
    albums = []
    for r in rows:
        count, present = int(r["track_count"] or 0), int(r["tracks_present"] or 0)
        albums.append({
            "id": r["id"], "title": r["title"], "album_type": r["album_type"],
            "year": r["year"], "image_url": r["image_url"], "added_at": r["added_at"],
            "monitored": bool(r["monitored"]), "artist_id": r["artist_id"],
            "artist_name": r["artist_name"], "track_count": count,
            "tracks_present": present, "tracks_missing": max(0, count - present),
            "provider_ids": _provider_ids(r),
        })
    return albums, int(total)


# --- Songs view (upstream #1906) ---------------------------------------------

# A filtered count stops here and the page says "1,000+" (upstream's cap).
SONGS_COUNT_CAP = 1000
# what "lossless" means for the Songs filter: the file's extension (upstream)
_LOSSLESS_EXTS = ('flac', 'wav', 'aiff', 'aif', 'ape', 'wv', 'dsf', 'dff', 'alac')
_SONG_FROM = ("FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id"
              " LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id")


def _live_file_sql(track: str) -> str:
    """``owned_f`` is a live file of ``track`` in the caller's library."""
    from .sql_util import _LIVE_FILE
    return f"owned_f.track_id = {track}.id AND {_LIVE_FILE.format(owner=owner_clause())}"


def _song_files_sql(track: str) -> str:
    """The caller's live files of ``track`` (alias ``owned_f``)."""
    return f"FROM lib2_track_files owned_f WHERE {_live_file_sql(track)}"


def _song_copies_sql() -> str:
    """Live files of every song with ``t``'s title by ``t``'s album artist:
    upstream's copies (title + artist), counted per file as the library v2
    catalogue keeps one track row with several files."""
    return ("(SELECT COUNT(*) FROM lib2_tracks t2 JOIN lib2_albums al2 ON al2.id = t2.album_id"
            " CROSS JOIN lib2_track_files owned_f"
            " WHERE LOWER(t2.title) = LOWER(t.title)"
            f" AND al2.primary_artist_id IS al.primary_artist_id AND {_live_file_sql('t2')})")


def _fold_sql(column: str) -> str:
    """``column`` folded like ``normalize_for_comparison`` (unidecode +
    lowercase, upstream's *_norm columns). Only a value with a non-ASCII
    character pays for the Python fold; plain ASCII is SQLite's own LOWER,
    so a search over a big library stays a C-speed scan."""
    return (f"(CASE WHEN {column} GLOB '*[^ -~]*' THEN norm_text({column})"
            f" ELSE LOWER({column}) END)")


_SONG_SORTS = {
    "title": "{title}, t.id",
    "recent": "t.added_at IS NULL, t.added_at DESC, t.id DESC",
    "artist": ("COALESCE(ar.sort_name, ar.name) COLLATE NOCASE, al.primary_artist_id,"
               " al.title COLLATE NOCASE, al.id, t.disc_number, t.track_number, t.id"),
    "album": "al.title COLLATE NOCASE, al.id, t.disc_number, t.track_number, t.id",
    "year": ("al.year IS NULL, al.year DESC, al.title COLLATE NOCASE, al.id,"
             " t.disc_number, t.track_number, t.id"),
}


logger = get_logger("library2.queries")

# The sorts above read every song and sort them all: ~25 s a page on a 310k
# library (3.6.1 walked an index). With these indexes the same order is read
# off an index, one page at a time (25 s -> 0.03 s). Built once, off the
# startup path (bootstrap.run_deferred_backfills): the two on lib2_tracks
# read the whole table. Until they exist the sorts run as before, which is
# faster than an index walk without its index.
SONG_SORT_INDEXES = {
    "idx_lib2_tracks_added_order": "lib2_tracks(added_at, id, album_id)",
    "idx_lib2_tracks_album_order": "lib2_tracks(album_id, disc_number, track_number, id)",
    "idx_lib2_albums_title_order": "lib2_albums(title COLLATE NOCASE, id)",
    "idx_lib2_albums_year_order": "lib2_albums(year DESC, title COLLATE NOCASE, id)",
    "idx_lib2_albums_artist_order": "lib2_albums(primary_artist_id, title COLLATE NOCASE, id)",
    "idx_lib2_artists_sort_order": "lib2_artists(COALESCE(sort_name, name) COLLATE NOCASE, id)",
}
_TRACK_ORDER = "t.disc_number, t.track_number, t.id"
_ALBUM_WALK = ("FROM lib2_albums al CROSS JOIN lib2_tracks t ON t.album_id = al.id"
               " LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id")
# the same order as _SONG_SORTS, written the way the indexes are. "x IS NULL,
# x DESC" is "x DESC": sqlite sorts NULL lowest, so DESC already puts it last
_INDEXED_SONG_SORTS = {
    "recent": ("FROM lib2_tracks t CROSS JOIN lib2_albums al ON al.id = t.album_id"
               " LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id",
               "t.added_at DESC, t.id DESC"),
    "album": (_ALBUM_WALK, f"al.title COLLATE NOCASE, al.id, {_TRACK_ORDER}"),
    "year": (_ALBUM_WALK, f"al.year DESC, al.title COLLATE NOCASE, al.id, {_TRACK_ORDER}"),
    # albums whose artist row is gone sort first (no name), see _artist_sorted_ids
    "artist": ("FROM lib2_artists ar CROSS JOIN lib2_albums al ON al.primary_artist_id = ar.id"
               " CROSS JOIN lib2_tracks t ON t.album_id = al.id",
               f"COALESCE(ar.sort_name, ar.name) COLLATE NOCASE, ar.id,"
               f" al.title COLLATE NOCASE, al.id, {_TRACK_ORDER}"),
}
_sort_indexes_ready: set = set()


def ensure_song_sort_indexes(conn) -> int:
    """Create the Songs sort indexes that are missing; how many were made.
    Never raises: without them the sorts are slow, not wrong."""
    made = 0
    for name, target in SONG_SORT_INDEXES.items():
        try:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
                            (name,)).fetchone():
                continue
            conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {target}")
            conn.commit()
            made += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("songs sort index %s not built (retried next start): %s", name, exc)
    return made


def ensure_album_sort_indexes(conn) -> int:
    """Create the album grid's sort indexes that are missing; how many were
    made. Never raises: without them a page sorts every release, as before."""
    from database.music_database import _library_sort_key_sql
    made = 0
    for name, target in ALBUM_SORT_INDEXES.items():
        try:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
                            (name,)).fetchone():
                continue
            # replace, not format: the A-Z key's strip set holds braces
            target = target.replace("{key}", _library_sort_key_sql("title"))
            conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {target}")
            conn.commit()
            made += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("album sort index %s not built (retried next start): %s", name, exc)
    return made


def song_sort_indexes_ready(conn) -> bool:
    """Every Songs sort index exists in this database (kept once true)."""
    db_file = conn.execute("PRAGMA database_list").fetchone()[2]
    if db_file and db_file in _sort_indexes_ready:
        return True
    names = list(SONG_SORT_INDEXES)
    have = {r[0] for r in conn.execute(
        f"SELECT name FROM sqlite_master WHERE type='index' AND name IN ({','.join('?' * len(names))})",
        names)}
    ready = have == set(names)
    if ready and db_file:
        _sort_indexes_ready.add(db_file)
    return ready


def _artist_sorted_ids(conn, where_sql: str, params: Dict[str, Any], limit: int,
                       offset: int) -> List[int]:
    """One page of the artist sort: songs on albums whose artist row is gone
    first (their name is NULL, which sorts first), then the artist index walk."""
    gone = [r[0] for r in conn.execute(
        "SELECT primary_artist_id FROM lib2_albums EXCEPT SELECT id FROM lib2_artists")]
    lead: List[int] = []
    if gone:
        lead = [r[0] for r in conn.execute(
            f"SELECT t.id {_ALBUM_WALK} WHERE al.primary_artist_id IN"
            f" (SELECT value FROM json_each(:gone)) AND {where_sql}"
            f" ORDER BY al.primary_artist_id, al.title COLLATE NOCASE, al.id, {_TRACK_ORDER}",
            {**params, "gone": json.dumps(gone)})]
    head = lead[offset:offset + limit]
    if len(head) >= limit:
        return head
    frm, order = _INDEXED_SONG_SORTS["artist"]
    rest = [r[0] for r in conn.execute(
        f"SELECT t.id {frm} WHERE {where_sql} ORDER BY {order} LIMIT :limit OFFSET :offset",
        {**params, "limit": limit - len(head), "offset": max(0, offset - len(lead))})]
    return head + rest


_song_count_cache: Dict[tuple, int] = {}


def _explicit_override_stamp(conn) -> tuple:
    """Lightweight fingerprint of explicit metadata overrides so the cached
    clean song count invalidates immediately when a user flips explicit."""
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_metadata_overrides'"
    ).fetchone():
        return ()
    return tuple(conn.execute(
        "SELECT entity_type, entity_id, value_json FROM lib2_metadata_overrides "
        "WHERE field_name = 'explicit' ORDER BY entity_type, entity_id"
    ).fetchall())


def _unfiltered_song_count(conn, base: str, params: Dict[str, Any], *,
                           hide_explicit: bool = False) -> int:
    """The whole library's song count: a pass over every track (~2s on 310k),
    so it is kept until a live file changes (the file triggers bump
    ``song_count_version``) or the caller's library scope differs."""
    from .song_search import song_count_version
    version = song_count_version(conn)
    key = None
    if version is not None:
        db_file = conn.execute("PRAGMA database_list").fetchone()[2]
        ov = _explicit_override_stamp(conn) if hide_explicit else ()
        key = (db_file, owner_clause(), version, bool(hide_explicit), ov)
        if key in _song_count_cache:
            return _song_count_cache[key]
    total = conn.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
    if key is not None:
        if len(_song_count_cache) > 64:
            _song_count_cache.clear()
        _song_count_cache[key] = total
    return total


def _song_catalogue_membership(conn) -> str:
    """Tracks searchable in the library: every track on a library release
    (``_album_membership``: owned, monitored, or carrying a wanted track), plus
    any individually monitored track visible in this scope."""
    album_mem = _album_membership(conn)
    track_mon = monitored_sql("track", "t")
    visible = scope_visibility_sql("track", "t")
    extra = f"({track_mon} = 1 AND {visible})" if visible else f"{track_mon} = 1"
    return f"(({album_mem}) OR {extra})"


def list_songs(conn, *, search: str = "", letter: str = "all", sort: str = "title",
               dupes: bool = False, quality: str = "", page: int = 1, limit: int = 75,
               profile_id: int = 1, owned_only: bool = False,
               catalogue: bool = False, hide_explicit: bool = False) -> Dict[str, Any]:
    """The library's songs (upstream #1906): every catalogue track with a live
    file in the caller's library, searchable by title and artist.

    ``catalogue`` (the library page's own lists only) widens a search to
    wishlisted/monitored tracks and enriched tracks on releases already in the
    library, ranked behind owned matches within the same match tier. Off by
    default: the player, the apps and every other caller play what they get,
    and an unowned row has no file. Also off for a file-only filter
    (``dupes``, ``quality``), ``owned_only``, and a search the search index
    can't answer, so the wider membership check only ever runs on the index's
    hits, never over the whole catalogue.

    A search orders by match (exact title, title prefix, title, then artist)
    whatever the sort. ``dupes`` keeps songs with more than one copy;
    ``quality`` is 'lossless' (by the file's extension) or 'upgradable' (the
    Wanted "Cutoff Unmet" verdict, this fork's "could be better")."""
    page = max(1, int(page))
    limit = max(1, min(int(limit), 500))
    q = str(search or "").strip()
    include_unowned = bool(q) and catalogue and not dupes and not quality and not owned_only
    # the membership is settled once the search knows it has index hits
    where = [""]
    params: Dict[str, Any] = {}
    if letter and letter != "all":
        from database.music_database import _library_stripped_sql
        first = f"LOWER(SUBSTR({_library_stripped_sql('t.title')}, 1, 1))"
        if letter == "#":
            where.append(f"{first} NOT GLOB '[a-z]'")
        else:
            params["letter"] = letter.lower()[:1]
            where.append(f"{first} = :letter")
    if dupes:
        where.append(f"{_song_copies_sql()} > 1")
    if quality == "lossless":
        exts = " OR ".join(f"LOWER(owned_f.path) LIKE '%.{ext}'" for ext in _LOSSLESS_EXTS)
        where.append(f"EXISTS (SELECT 1 {_song_files_sql('t')} AND ({exts}))")
    elif quality == "upgradable":
        # the Cutoff Unmet tab's cached list: evaluating the whole library
        # (~19 s at 300k) for every page, sort and letter was the cost
        # (review 5 R5-G-2)
        from .wanted_views import _cutoff_unmet_cached
        params["unmet"] = json.dumps(sorted({
            int(row["track_id"])
            for row in _cutoff_unmet_cached(conn, search="", profile_id=profile_id)}))
        where.append("t.id IN (SELECT value FROM json_each(:unmet))")
    order = _SONG_SORTS.get(sort, _SONG_SORTS["title"]).replace("{title}", _alpha_key("t.title"))
    if q:
        # both sides folded the way upstream's *_norm columns are, so "sand"
        # finds "Sánd" and "SÁND" finds "Sand"
        from core.text.normalize import normalize_for_comparison
        conn.create_function("norm_text", 1, lambda x: normalize_for_comparison(x) if x else "",
                             deterministic=True)
        # a query unidecode folds away entirely ("♥") must not match everything
        fq = normalize_for_comparison(q) or q.lower()
        escaped = fq.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params.update(q=fq, prefix=f"{escaped}%", like=f"%{escaped}%")
        # the search index answers the same rows without a pass over the
        # catalogue; None means it can't (not built yet, or a query it can't
        # serve exactly), and the folded scan below runs as before
        from .song_search import matching_ids
        hits = matching_ids(conn, fq)
        include_unowned = include_unowned and hits is not None
        if hits is not None:
            params["hits"] = json.dumps(hits)
            where.append("t.id IN (SELECT value FROM json_each(:hits))")
        else:
            tokens = [tok for tok in fq.split() if tok]
            if len(tokens) > 1:
                tok_clauses = []
                for idx, tok in enumerate(tokens):
                    esc_tok = tok.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                    tk = f"stok_{idx}"
                    params[tk] = f"%{esc_tok}%"
                    tok_clauses.append(
                        f"({_fold_sql('t.title')} LIKE :{tk} ESCAPE '\\'"
                        f" OR {_fold_sql('t.track_artist')} LIKE :{tk} ESCAPE '\\'"
                        f" OR {_fold_sql('ar.name')} LIKE :{tk} ESCAPE '\\')"
                    )
                where.append("(" + " AND ".join(tok_clauses) + ")")
            else:
                title = f"{_fold_sql('t.title')} LIKE :like ESCAPE '\\'"
                where.append(f"({title} OR {_fold_sql('t.track_artist')} LIKE :like ESCAPE '\\'"
                             f" OR {_fold_sql('ar.name')} LIKE :like ESCAPE '\\')")
        # the hits carry their folded title (``ft``), read by the ranking
        # below instead of folding every hit again per ORDER BY term
        owned_tie = " t.owned DESC," if include_unowned else ""
        order = (f"CASE WHEN t.ft = :q THEN 0 WHEN t.ft LIKE :prefix ESCAPE '\\' THEN 1"
                 f" WHEN t.ft LIKE :like ESCAPE '\\' THEN 2 ELSE 3 END,{owned_tie}"
                 f" (CASE WHEN t.ft LIKE :like ESCAPE '\\' THEN t.ak END) COLLATE NOCASE,"
                 f" t.album_id, t.disc_number, t.track_number, t.id")
    where[0] = (_song_catalogue_membership(conn) if include_unowned
                else f"EXISTS (SELECT 1 {_song_files_sql('t')})")
    if hide_explicit:
        from core.subsonic.library import _has_overrides, track_explicit_sql
        where.append(f"NOT {track_explicit_sql('t', 'al', _has_overrides(conn))}")
    base = f"{_SONG_FROM} WHERE {' AND '.join(where)}"
    filtered = bool(q) or (letter not in ("", "all")) or dupes or bool(quality)
    if filtered:
        total = conn.execute(
            f"SELECT COUNT(*) FROM (SELECT 1 {base} LIMIT {SONGS_COUNT_CAP + 1})", params).fetchone()[0]
    else:
        total = _unfiltered_song_count(conn, base, params, hide_explicit=hide_explicit)
    owned_col = (f", CASE WHEN EXISTS (SELECT 1 {_song_files_sql('t')}) THEN 1 ELSE 0 END AS owned"
                 if include_unowned else "")
    page_sql = (f"WITH hits AS MATERIALIZED (SELECT t.id, t.album_id, t.disc_number, t.track_number,"
                f" {_fold_sql('t.title')} AS ft, {_alpha_key('t.title')} AS ak{owned_col} {base})"
                f" SELECT t.id FROM hits t" if q else f"SELECT t.id {base}")
    indexed = (not q and sort in _INDEXED_SONG_SORTS and total
               and song_sort_indexes_ready(conn))
    offset = (page - 1) * limit
    where_sql = " AND ".join(where)
    if not total:
        ids = []
    elif indexed and sort == "artist":
        ids = _artist_sorted_ids(conn, where_sql, params, limit, offset)
    elif indexed:
        frm, indexed_order = _INDEXED_SONG_SORTS[sort]
        ids = [r[0] for r in conn.execute(
            f"SELECT t.id {frm} WHERE {where_sql} ORDER BY {indexed_order}"
            " LIMIT :limit OFFSET :offset", {**params, "limit": limit, "offset": offset})]
    else:
        ids = [r[0] for r in conn.execute(
            f"{page_sql} ORDER BY {order} LIMIT :limit OFFSET :offset",
            {**params, "limit": limit, "offset": offset})]
    songs = song_rows(conn, ids)
    capped = filtered and total > SONGS_COUNT_CAP
    total = min(total, SONGS_COUNT_CAP) if capped else total
    total_pages = (total + limit - 1) // limit
    return {"songs": songs, "pagination": {
        "page": page, "limit": limit, "total_count": total, "total_capped": capped,
        "total_pages": total_pages, "has_prev": page > 1,
        # a capped search keeps paging while pages come back full
        "has_next": page < total_pages or (capped and len(songs) == limit)}}


def shuffle_song_ids(conn, *, count: int = 150, rounds: int = 8,
                     rng: Optional[Any] = None, seed: str = "") -> List[int]:
    """songs from all over the caller's library in a random order, for
    "shuffle my library" (the app's home screen widget). ORDER BY RANDOM()
    would sort the whole catalogue; this draws random ids under the largest
    one and keeps those with a live file here: primary-key lookups, so a
    300k-track library answers in milliseconds. a sparse id space just
    takes a few more draws; a tiny library falls back to all of it.

    ``seed`` draws the same songs in the same order each time (the guide's
    music channel, a new seed a day). songs added or removed meanwhile change
    only themselves: the range drawn from is rounded up, so a new largest id
    doesn't move every draw."""
    import random as _random
    rng = _random.Random(seed) if seed else rng or _random.SystemRandom()
    count = max(1, min(int(count), 500))
    top = conn.execute("SELECT MAX(id) FROM lib2_tracks").fetchone()[0]
    if not top:
        return []
    if seed:
        top = 1 << int(top).bit_length()
    owned = f"EXISTS (SELECT 1 {_song_files_sql('t')})"
    picked: List[int] = []
    seen: set = set()
    for _ in range(rounds):
        want = count - len(picked)
        if want <= 0:
            break
        drawn = [rng.randint(1, int(top)) for _ in range(min(4 * want + 50, 5000))]
        draw = set(drawn) - seen
        seen |= draw
        if not draw:
            continue
        rows = conn.execute(
            f"SELECT t.id FROM lib2_tracks t WHERE t.id IN (SELECT value FROM json_each(:ids)) AND {owned}",
            {"ids": json.dumps(sorted(draw))}).fetchall()
        have = {int(r[0]) for r in rows}
        # in the order drawn, which is random already
        picked.extend([i for i in dict.fromkeys(drawn) if i in have][:want])
    if len(picked) < count and len(seen) >= int(top):
        return picked
    if not picked:
        # a small or very sparse library: take what there is
        rows = conn.execute(f"SELECT t.id FROM lib2_tracks t WHERE {owned} LIMIT 2000").fetchall()
        picked = [int(r[0]) for r in rows]
        rng.shuffle(picked)
        picked = picked[:count]
    return picked


def song_filters(conn, *, search: str = "", letter: str = "all", dupes: bool = False,
                 quality: str = "", profile_id: int = 1) -> tuple:
    """(where, params, listed) for ``_SONG_FROM``: the songs with a live file
    here that the Songs tab's filters leave, the same ones list_songs shows.
    ``listed``: the filter is a list of ids already, so reading every match is
    cheap"""
    where = [f"EXISTS (SELECT 1 {_song_files_sql('t')})"]
    params: Dict[str, Any] = {}
    if letter and letter != "all":
        from database.music_database import _library_stripped_sql
        first = f"LOWER(SUBSTR({_library_stripped_sql('t.title')}, 1, 1))"
        if letter == "#":
            where.append(f"{first} NOT GLOB '[a-z]'")
        else:
            params["letter"] = letter.lower()[:1]
            where.append(f"{first} = :letter")
    if dupes:
        where.append(f"{_song_copies_sql()} > 1")
    if quality == "lossless":
        exts = " OR ".join(f"LOWER(owned_f.path) LIKE '%.{ext}'" for ext in _LOSSLESS_EXTS)
        where.append(f"EXISTS (SELECT 1 {_song_files_sql('t')} AND ({exts}))")
    elif quality == "upgradable":
        from .wanted_views import _cutoff_unmet_cached
        params["unmet"] = json.dumps(sorted({
            int(row["track_id"])
            for row in _cutoff_unmet_cached(conn, search="", profile_id=profile_id)}))
        where.append("t.id IN (SELECT value FROM json_each(:unmet))")
    q = str(search or "").strip()
    if q:
        from core.text.normalize import normalize_for_comparison
        conn.create_function("norm_text", 1, lambda x: normalize_for_comparison(x) if x else "",
                             deterministic=True)
        fq = normalize_for_comparison(q) or q.lower()
        escaped = fq.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params["like"] = f"%{escaped}%"
        from .song_search import matching_ids
        hits = matching_ids(conn, fq)
        if hits is not None:
            params["hits"] = json.dumps(hits)
            where.append("t.id IN (SELECT value FROM json_each(:hits))")
        else:
            tokens = [tok for tok in fq.split() if tok]
            if len(tokens) > 1:
                tok_clauses = []
                for idx, tok in enumerate(tokens):
                    esc_tok = tok.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                    tk = f"stok_{idx}"
                    params[tk] = f"%{esc_tok}%"
                    tok_clauses.append(
                        f"({_fold_sql('t.title')} LIKE :{tk} ESCAPE '\\'"
                        f" OR {_fold_sql('t.track_artist')} LIKE :{tk} ESCAPE '\\'"
                        f" OR {_fold_sql('ar.name')} LIKE :{tk} ESCAPE '\\')"
                    )
                where.append("(" + " AND ".join(tok_clauses) + ")")
            else:
                title = f"{_fold_sql('t.title')} LIKE :like ESCAPE '\\'"
                where.append(f"({title} OR {_fold_sql('t.track_artist')} LIKE :like ESCAPE '\\'"
                             f" OR {_fold_sql('ar.name')} LIKE :like ESCAPE '\\')")
    return where, params, "unmet" in params or "hits" in params


def list_song_ids(conn, *, search: str = "", letter: str = "all", dupes: bool = False,
                  quality: str = "", profile_id: int = 1, limit: int = 50000) -> Dict[str, Any]:
    """All matching track IDs for the Songs tab's current filters (#2339).
    Uses the same predicates as list_songs so 'Select all matching' matches
    what the user sees across every page."""
    cap = max(1, min(int(limit), 100000))
    q = str(search or "").strip()
    unfiltered = not q and (not letter or letter == "all") and not dupes and not quality
    if unfiltered:
        from .sql_util import _LIVE_FILE
        rows = conn.execute(
            f"SELECT DISTINCT owned_f.track_id FROM lib2_track_files owned_f"
            f" JOIN lib2_tracks t ON t.id = owned_f.track_id"
            f" JOIN lib2_albums al ON al.id = t.album_id"
            f" WHERE {_LIVE_FILE.format(owner=owner_clause())}"
            f" ORDER BY owned_f.track_id LIMIT :cap",
            {"cap": cap + 1},
        ).fetchall()
    else:
        where, params, _ = song_filters(conn, search=search, letter=letter, dupes=dupes,
                                        quality=quality, profile_id=profile_id)
        base = f"{_SONG_FROM} WHERE {' AND '.join(where)}"
        rows = conn.execute(f"SELECT t.id {base} ORDER BY t.id LIMIT :cap", {**params, "cap": cap + 1}).fetchall()
    capped = len(rows) > cap
    ids = [int(r[0]) for r in rows[:cap]]
    return {"ids": ids, "total": len(ids), "capped": capped}


def guide_song_rows(conn, track_ids: List[int]) -> List[Dict[str, Any]]:
    """Only the fields used by the guide, in the playable shuffle's order."""
    if not track_ids:
        return []
    rows = conn.execute(
        f"""SELECT t.id, t.title, t.track_artist, ar.name, t.duration, t.album_id
              {_SONG_FROM}
             WHERE t.id IN (SELECT value FROM json_each(?))""", (json.dumps(track_ids),))
    by_id = {r[0]: {"id": r[0], "title": r[1] or "", "artist_name": r[2] or r[3] or "",
                    "duration": r[4], "album_id": r[5]} for r in rows}
    return [by_id[i] for i in track_ids if i in by_id]


def song_rows(conn, track_ids: List[int], *, per_file: bool = False) -> List[Dict[str, Any]]:
    """The Songs rows for ``track_ids`` in that order: upstream's LibrarySong
    shape on catalogue ids, plus ``track_id`` and the live ``file_ids`` a
    removal acts on. ``per_file`` gives one row per live file (the copies
    comparison), its id ``<track>:<file>``; otherwise the track's best file."""
    if not track_ids:
        return []
    from .sql_util import intent_profile_id, scoped_primary_file_join
    files_join = (f"JOIN lib2_track_files f ON f.id IN (SELECT owned_f.id {_song_files_sql('t')})"
                  if per_file else f"LEFT JOIN lib2_track_files f ON {scoped_primary_file_join('t', 'f')}")
    track_monitored = monitored_sql("track", "t")
    rows = conn.execute(
        f"""SELECT t.id, t.title, t.track_number, t.disc_number, t.duration, t.play_count,
                   t.track_artist, t.album_id, al.title AS album_title, al.image_url, al.year,
                   COALESCE(ar.canonical_artist_id, ar.id) AS artist_id, ar.name AS artist_name,
                   f.id AS file_id, f.path, f.bitrate, f.sample_rate, f.bit_depth, f.size,
                   (SELECT json_group_array(owned_f.id) {_song_files_sql('t')}) AS file_ids,
                   {_song_copies_sql()} AS copies,
                   COALESCE(w.wanted, {track_monitored}) AS is_wanted
              {_SONG_FROM} {files_join}
              LEFT JOIN lib2_wanted_tracks w
                     ON w.track_id = t.id AND w.profile_id = {intent_profile_id()}
             WHERE t.id IN (SELECT value FROM json_each(:ids))""",
        {"ids": json.dumps([int(i) for i in track_ids])}).fetchall()
    order = {int(tid): n for n, tid in enumerate(track_ids)}
    songs = []
    for r in sorted(rows, key=lambda r: (order[r["id"]], r["file_id"] or 0)):
        path = r["path"] or ""
        ext = os.path.splitext(path)[1].lstrip(".").upper()
        songs.append({
            "id": f"{r['id']}:{r['file_id']}" if per_file else r["id"],
            "track_id": r["id"],
            "file_ids": [r["file_id"]] if per_file else _json_list(r["file_ids"]),
            # the file this row shows (a list row: the track's best file); a
            # row's delete acts on it alone, as 3.6.1's one-row-one-file did
            "file_id": r["file_id"],
            "title": r["title"] or "",
            # a compilation's row names its own artist; the album artist is the fallback
            "artist_name": r["track_artist"] or r["artist_name"] or "",
            "artist_id": r["artist_id"], "album_id": r["album_id"],
            "album_title": r["album_title"] or "", "album_thumb_url": r["image_url"],
            "year": r["year"], "track_number": r["track_number"],
            "disc_number": r["disc_number"], "duration": r["duration"],
            "bitrate": _bitrate_kbps(r["bitrate"]),
            "sample_rate": r["sample_rate"], "bit_depth": r["bit_depth"],
            "format": ext if 1 < len(ext) <= 5 else "", "file_path": path,
            "play_count": r["play_count"] or 0, "file_size": r["size"],
            "copies": max(1, int(r["copies"] or 0)) if path else 0,
            "wishlisted": bool(not path and r["is_wanted"]),
        })
    return songs


def song_copies(conn, track_id: int) -> List[Dict[str, Any]]:
    """Every copy of one song (its title by its album artist) in the caller's
    library, one row per file, best file first: lossless before lossy, then
    the higher bitrate. [] for a track it doesn't know."""
    ids = [r[0] for r in conn.execute(
        f"""SELECT t2.id FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id
              JOIN lib2_tracks t2 ON LOWER(t2.title) = LOWER(t.title)
              JOIN lib2_albums al2 ON al2.id = t2.album_id
                                  AND al2.primary_artist_id IS al.primary_artist_id
             WHERE t.id = ? AND EXISTS (SELECT 1 {_song_files_sql('t2')})
             ORDER BY t2.id""", (int(track_id),))]
    lossless = {e.upper() for e in _LOSSLESS_EXTS}
    return sorted(song_rows(conn, ids, per_file=True),
                  key=lambda s: (s["format"] not in lossless, -(s["bitrate"] or 0)))


def list_artist_track_files(conn, artist_id: int, *, search: str = "",
                            page: int = 1, limit: int = 100
                            ) -> Tuple[List[Dict[str, Any]], int]:
    """Paginated flat file list for one artist (C2: Lidarr "Manage Track
    Files"). Mirrors ``core.library2.file_delete._scope_snapshot``'s artist
    scope exactly (alias-group ``primary_artist_id``, non-deleted files) so a selection
    made from this list lines up with what the ADR-05 preview/execute
    endpoints will actually see for the same file ids.
    """
    page = max(1, int(page))
    limit = max(1, min(int(limit), 500))
    offset = (page - 1) * limit
    from core.library2.artist_aliases import resolve_alias_group

    artist_ids = resolve_alias_group(conn, artist_id)
    artist_marks = ",".join(f":artist_id_{i}" for i in range(len(artist_ids)))
    # The file ids this returns are exactly what the ADR-05 preview/execute
    # endpoints accept, so an unscoped list is a way to select -- and destroy --
    # another library's files. The clause has to match _scope_snapshot's.
    clauses = [f"al.primary_artist_id IN ({artist_marks})", "tf.file_state <> 'deleted'"]
    _owner = owner_clause(column="tf.owner_profile_id")
    if _owner:
        clauses.append(_owner.replace(" AND ", "", 1))
    params: Dict[str, Any] = {
        f"artist_id_{i}": value for i, value in enumerate(artist_ids)
    }
    if search:
        clauses.append("(t.title LIKE :like OR al.title LIKE :like)")
        params["like"] = f"%{search}%"
    where = "WHERE " + " AND ".join(clauses)

    total = conn.execute(
        f"""SELECT COUNT(*) AS c FROM lib2_track_files tf
             JOIN lib2_tracks t ON t.id = tf.track_id
             JOIN lib2_albums al ON al.id = t.album_id
            {where}""",
        params,
    ).fetchone()["c"]

    rows = conn.execute(
        f"""SELECT tf.id AS file_id, tf.track_id, tf.path, tf.size, tf.format,
                   tf.bitrate, tf.sample_rate, tf.bit_depth, tf.quality_tier,
                   tf.file_state, tf.is_primary, tf.primary_manual,
                   tf.file_role, tf.derived_from_file_id,
                   tf.acquired_quality_json, tf.retention_json, tf.added_at,
                   t.title AS track_title, t.track_number, t.disc_number,
                   al.id AS album_id, al.title AS album_title
              FROM lib2_track_files tf
              JOIN lib2_tracks t ON t.id = tf.track_id
              JOIN lib2_albums al ON al.id = t.album_id
             {where}
             ORDER BY al.title, t.disc_number, t.track_number, tf.id
             LIMIT :limit OFFSET :offset""",
        {**params, "limit": limit, "offset": offset},
    ).fetchall()

    files = [
        {
            **pick(r, "file_id", "track_id", "track_title", "track_number", "disc_number",
                   "album_id", "album_title", "path", "size", "format", "bitrate", "sample_rate",
                   "bit_depth", "quality_tier", "file_state"),
            "is_primary": bool(r["is_primary"]),
            "primary_manual": bool(r["primary_manual"]),
            "file_role": r["file_role"] or "master",
            **pick(r, "derived_from_file_id", "acquired_quality_json", "retention_json",
                   "added_at"),
        }
        for r in rows
    ]
    return files, total


def get_artist(conn, artist_id: int) -> Optional[Dict[str, Any]]:
    """Artist detail: header + albums and singles grouped separately.

    §40: resolves ``artist_id``'s alias group first — works whether it is the
    canonical row or one of its linked aliases, so an old deep link to an
    alias id still resolves. Albums/EPs/singles are the UNION of every group
    member's own releases (each keeps its own ``lib2_albums`` rows, nothing
    is reassigned); the header fields (bio/image/genres/...) always come from
    the CANONICAL row.
    """
    # whose library this page is (#1199). Built per call: the scope belongs
    # to whoever is asking, and while SCOPE_PARKED is true it is empty, so
    # every query here is byte for byte the one that ran before.
    tf_owner = owner_clause(column="tf.owner_profile_id")
    f_owner = owner_clause(column="f.owner_profile_id")
    from core.library2.artist_aliases import resolve_alias_group
    group = resolve_alias_group(conn, artist_id)
    canonical_id = group[0]
    a = conn.execute("SELECT * FROM lib2_artists WHERE id = ?", (canonical_id,)).fetchone()
    if a is None:
        return None
    artist_effective, artist_overrides = project_metadata(
        conn,
        entity_type="artist",
        entity_id=a["id"],
        provider_fields=dict(a),
    )
    artist_profile = _quality_profile_assignment(conn, "artists", a["id"])
    qp = conn.execute(
        "SELECT * FROM quality_profiles WHERE id = ?", (artist_profile["id"],)
    ).fetchone()

    group_marks = ",".join("?" for _ in group)
    from core.library2.recording_links import owned_by_recording_sql
    owned_elsewhere = owned_by_recording_sql(conn, "t")
    album_rows = conn.execute(
        f"""
        WITH artist_albums AS (
            SELECT aa.album_id
              FROM lib2_album_artists aa
             WHERE aa.artist_id IN ({group_marks})
            UNION
            SELECT t.album_id
              FROM lib2_track_artists ta
              JOIN lib2_tracks t ON t.id=ta.track_id
             WHERE ta.artist_id IN ({group_marks})
        ),
        -- Scoped to THIS artist's albums. Neither this CTE nor album_size
        -- below used to be, so opening any artist page ranked every file row
        -- in the library and grouped every album in the database: 491 ms for a
        -- ONE-album artist at 320k tracks, and the same 491 ms for a
        -- 105-album artist -- the cost was entirely library-wide (PERF-03).
        -- `list_artists` had the identical defect and it was fixed there
        -- (perf25-03); this one was missed.
        track_primary_files AS (
            SELECT tf.track_id, t2.album_id, tf.size,
                   ROW_NUMBER() OVER (
                       PARTITION BY tf.track_id ORDER BY {primary_order('tf')}
                   ) AS rank
              -- CROSS JOIN: sqlite otherwise led with every file in the
              -- library and joined this artist's albums onto it (~1s an
              -- artist page). the small side has to lead.
              FROM artist_albums aa2
              CROSS JOIN lib2_tracks t2 ON t2.album_id=aa2.album_id
              CROSS JOIN lib2_track_files tf ON tf.track_id=t2.id
             WHERE COALESCE(tf.file_state, 'active') <> 'deleted'{tf_owner}
        ),
        -- I8: disk-space roll-up per album, computed separately from the
        -- files_present fan-out below (that join isn't restricted to one row
        -- per track, so a SUM(size) sharing it would double-count).
        album_size AS (
            -- off the files above, which know their album: asking lib2_tracks
            -- again walked every song there is, 2.1 million steps an artist page
            -- on 312,000 of them (tests/perf/test_sql_budgets.py)
            SELECT pf.album_id, COALESCE(SUM(pf.size), 0) AS total_size_bytes
              FROM track_primary_files pf
             WHERE pf.rank=1
             GROUP BY pf.album_id
        )
        SELECT al.id, al.title, al.album_type, al.release_date, al.year,
               al.image_url, {monitored_sql("album", "al")} AS monitored, al.quality_profile_id,
               al.quality_profile_explicit, al.track_count,
               al.expected_track_count, al.origin, al.spotify_id, al.musicbrainz_id,
               al.musicbrainz_release_group_id, al.release_group_types,
               al.secondary_types,
               al.external_ids, al.primary_artist_id,
               pa.quality_profile_id AS artist_quality_profile_id,
               pa.quality_profile_explicit AS artist_quality_profile_explicit,
               al.explicit, al.label, al.style, al.mood,
               COUNT(DISTINCT t.id) AS db_track_count,
               COUNT(DISTINCT CASE
                   WHEN (tf.id IS NOT NULL
                         AND COALESCE(tf.file_state, 'active')
                             NOT IN ('missing_confirmed','deleted'))
                     OR ({owned_elsewhere})
                   THEN t.id END) AS files_present,
               -- #2194: tracks with a file of this release's own. files_present
               -- also counts audio held under another release, which a rename
               -- of this release can't move: Preview rename scopes by this
               COUNT(DISTINCT CASE
                   WHEN tf.id IS NOT NULL AND tf.path IS NOT NULL AND tf.path <> ''
                    AND COALESCE(tf.file_state, 'active')
                        NOT IN ('missing_confirmed','deleted')
                   THEN t.id END) AS own_files_present,
               -- Guide §5: "My Library" means `origin='library' OR monitored`.
               -- A wanted TRACK on an otherwise unowned release satisfies that
               -- just as much as a monitored album does — without this count
               -- bookmarking a single top track wrote a wishlist row the user
               -- could then not find anywhere in their library.
               COUNT(DISTINCT CASE WHEN {monitored_sql("track", "t")}=1 THEN t.id END) AS monitored_tracks,
               -- What "missing" is allowed to mean: a track you still want and
               -- do not have. Unmonitoring the two interludes you never intend
               -- to own used to leave the album reading "2 missing" forever,
               -- with no way to reach zero except downloading music you had
               -- explicitly said no to.
               -- `wanted` first, `monitored` as the fallback: that is exactly
               -- what the album detail projects per row, and the two views
               -- disagreeing about the same number would be its own bug.
               COUNT(DISTINCT CASE
                   WHEN COALESCE(w.wanted, {monitored_sql("track", "t")})=1 AND NOT EXISTS (
                       SELECT 1 FROM lib2_track_files f
                        WHERE f.track_id=t.id
                          AND COALESCE(f.file_state,'active')
                              NOT IN ('missing_confirmed','deleted'){f_owner})
                    -- §49.6(c): and it is not already on disk under another
                    -- release. The album detail draws that row as present, so
                    -- counting it as a gap here would be the same disagreement
                    -- the comment above exists to prevent.
                    AND NOT ({owned_elsewhere})
                   THEN t.id END) AS monitored_missing,
               COALESCE(asz.total_size_bytes, 0) AS total_size_bytes
        FROM artist_albums aa
        CROSS JOIN lib2_albums al ON al.id = aa.album_id
        JOIN lib2_artists pa ON pa.id=al.primary_artist_id
        LEFT JOIN lib2_tracks t ON t.album_id=al.id
        LEFT JOIN lib2_track_files tf ON tf.track_id=t.id{tf_owner}
        LEFT JOIN lib2_wanted_tracks w ON w.track_id=t.id AND w.profile_id={intent_profile_id()}
        LEFT JOIN album_size asz ON asz.album_id=al.id
        GROUP BY al.id
        ORDER BY al.year DESC, {_alpha_key("al.title")}
        """,
        (*tuple(group), *tuple(group)),
    ).fetchall()

    projected_albums = project_metadata_many(
        conn,
        entity_type="release_group",
        provider_fields={int(row["id"]): dict(row) for row in album_rows},
    )
    own_ids = _own_release_ids(conn, album_rows, group)
    albums, eps, singles, appears_on = [], [], [], []
    for r in album_rows:
        effective, overrides = projected_albums[int(r["id"])]
        album_owns_profile = bool(r["quality_profile_explicit"])
        artist_owns_profile = bool(r["artist_quality_profile_explicit"])
        album_profile = {
            "source": "album" if album_owns_profile else (
                "artist" if artist_owns_profile else "global"
            ),
            "source_id": r["id"] if album_owns_profile else (
                r["primary_artist_id"] if artist_owns_profile else None
            ),
            "explicit": album_owns_profile,
        }
        present = r["files_present"] or 0
        # Total = the metadata's true track count when known, so partial albums
        # show "have / total" and the missing count is visible (Lidarr-style).
        total = max(r["expected_track_count"] or 0, r["db_track_count"] or 0,
                    r["track_count"] or 0, present)
        entry = {
            "id": r["id"],
            **pick(effective, "title", "album_type", "release_date", "year", "image_url"),
            "monitored": bool(r["monitored"]),
            "quality_profile_id": r["quality_profile_id"],
            "quality_profile_source": album_profile["source"],
            "quality_profile_source_id": album_profile["source_id"],
            "quality_profile_explicit": album_profile["explicit"],
            "origin": r["origin"] or "library",
            "spotify_id": r["spotify_id"],
            # the release card's "view on musicbrainz" link
            "musicbrainz_id": r["musicbrainz_id"],
            # #2055: what kind of release it is (live, soundtrack, ...), None
            # when nobody has said: the page then goes by the title
            "release_types": _release_types(r),
            # a release you don't have opens dev's download modal from its
            # provider id, the way the provider page did
            "provider_ids": _album_provider_ids(r),
            "explicit": (bool(effective["explicit"]) if effective["explicit"] is not None else None),
            "label": effective["label"],
            "style": effective["style"],
            "mood": effective["mood"],
            "track_count": total,
            "tracks_present": present,
            # #2194: of those, the ones with a file here (not borrowed)
            "own_files_present": r["own_files_present"] or 0,
            # Rows the provider promised but that do not exist yet always
            # count: a slot with no row is not a track anyone said no to, and
            # `lib2_albums.monitored` cannot stand in for intent here — the
            # importer clears it precisely BECAUSE a release is incomplete, so
            # gating on it would hide the gaps on exactly the albums that have
            # them.
            "tracks_missing": (r["monitored_missing"] or 0)
            + max(0, total - (r["db_track_count"] or 0)),
            "monitored_tracks": r["monitored_tracks"] or 0,
            "total_size_bytes": r["total_size_bytes"] or 0,
            "user_overrides": overrides,
        }
        if int(r["id"]) not in own_ids:
            appears_on.append(entry)
        elif effective["album_type"] == "single":
            singles.append(entry)
        elif effective["album_type"] == "ep":
            eps.append(entry)
        else:
            albums.append(entry)

    # a release held as two rows (a stray track filed as its own album, a
    # provider entry beside the owned copy) is one release on the page
    from core.library2.release_display import stamp_display_groups
    stamp_display_groups(albums + eps + singles,
                         {int(r["id"]): r for r in album_rows})

    def _in_library(entries):
        return sum(1 for e in entries
                   if e["origin"] == "library" or e["monitored"] or e["monitored_tracks"])

    return {
        "id": a["id"],
        **pick(artist_effective, "name", "image_url", "summary", "style", "mood", "label"),
        "genres": _json_list(artist_effective["genres"]),
        # ldp-05: the rich artist header asks the shared provider endpoints
        # (top tracks) for this artist — those key off a provider id, and a
        # lib2 row id is not one. Expose what the row already stores instead
        # of making the client take a second round trip to /match-status.
        "provider_ids": _artist_provider_ids(a),
        "media_server_sources": _media_server_sources_many(
            conn, "artist", [int(a["id"])]).get(int(a["id"]), []),
        # iss32-E02: "both show as matched so you can't tell them apart."
        # An artist with a legacy counterpart is walked by the twelve metadata
        # workers and can carry provider bios; one born inside lib2 is served
        # by the native path, which resolves provider ids, artwork, genres and
        # the descriptive columns but not the Last.fm/Genius/Discogs bios
        # (those workers still write legacy rows — Stufe 2). Say which, instead
        # of letting the chips imply parity.
        "enrichment_depth": "full" if a["legacy_artist_id"] is not None else "native",
        # bio, tags and numbers from whichever source has them, last.fm first
        "about": _artist_about(a),
        "monitored": _scoped_flag(conn, "artist", a),
        "monitor_new_items": a["monitor_new_items"],
        "quality_profile": _quality_profile_dict(qp),
        "quality_profile_source": artist_profile["source"],
        "quality_profile_source_id": artist_profile["source_id"],
        "quality_profile_explicit": artist_profile["explicit"],
        "albums": albums,
        "eps": eps,
        "singles": singles,
        # releases the artist is credited on but not the album artist of
        # (core/library2/artist_page.appears_on_payload reads these)
        "appears_on": appears_on,
        # the artist's OWN tracks on those releases that are on disk here: the
        # releases' own counts are every track on them (810 for 2 chainz,
        # whose 62 tracks are guest verses)
        **_guest_track_counts(conn, group, [e["id"] for e in appears_on]),
        # the artist list's own rule: one outside it is browsed, its
        # discography read from the provider rather than written in
        "in_library": conn.execute(
            f"SELECT 1 FROM lib2_artists a WHERE a.id = ? AND {library_member_sql('a')}",
            (canonical_id,)).fetchone() is not None,
        "album_count": _in_library(albums) + _in_library(eps),
        "single_count": _in_library(singles),
        # a provider entry standing behind an owned copy is not a release to discover
        "discography_count": sum(
            1 for e in albums + eps + singles
            if e["origin"] == "discography" and e["release_lead_id"] == e["id"]),
        # when the provider discography was last walked: the page re-checks a
        # stale one for new releases on open
        "discography_synced_at": a["discography_synced_at"] if "discography_synced_at" in a.keys() else None,
        # I8: sum of each release's own total_size_bytes above — one source
        # of truth, no separate artist-wide aggregate query needed.
        "total_size_bytes": sum(e["total_size_bytes"] for e in albums + eps + singles),
        "user_overrides": artist_overrides,
    }


def _release_types(row) -> Optional[List[str]]:
    """What kind of release an album is (#2055): the types it was filed with
    when it has any, else its MusicBrainz release group's. None is "nobody
    has said", an empty list is a plain studio release."""
    from core.library2.release_group_types import stored_types
    try:
        filed = json.loads(row["secondary_types"] or "[]")
    except (TypeError, ValueError):
        filed = []
    filed = [str(v).strip().lower() for v in filed if v] if isinstance(filed, list) else []
    if filed:
        return filed
    return stored_types(row["release_group_types"], row["musicbrainz_release_group_id"])


def _album_provider_ids(row) -> Dict[str, str]:
    from .provider_ids import parse_external_ids
    ids = {k: str(v) for k, v in parse_external_ids(row["external_ids"]).items()
           if v and k in ("spotify", "deezer", "itunes", "musicbrainz", "tidal", "qobuz")}
    if row["spotify_id"]:
        ids.setdefault("spotify", str(row["spotify_id"]))
    return ids


def _guest_track_counts(conn, group, album_ids) -> Dict[str, int]:
    if not album_ids:
        return {"guest_track_count": 0, "guest_release_count": 0}
    marks = ",".join("?" for _ in group)
    # the caller's library, like every other file count on the page (#1199,
    # review 5 W2-WF-3)
    f_owner = owner_clause(column="f.owner_profile_id")
    row = conn.execute(
        f"""SELECT COUNT(DISTINCT t.id), COUNT(DISTINCT t.album_id)
              FROM lib2_track_artists x
              JOIN lib2_tracks t ON t.id = x.track_id
             WHERE x.artist_id IN ({marks})
               AND t.album_id IN (SELECT value FROM json_each(?))
               AND EXISTS (SELECT 1 FROM lib2_track_files f
                            WHERE f.track_id = t.id
                              AND COALESCE(f.file_state, 'active') = 'active'{f_owner})""",
        (*[int(g) for g in group], json.dumps([int(a) for a in album_ids])),
    ).fetchone()
    return {"guest_track_count": int(row[0] or 0), "guest_release_count": int(row[1] or 0)}


def _own_release_ids(conn, album_rows, group) -> set:
    """The releases that are the artist's own, out of every one they're
    credited on. A release they only guest on (SZA's SOS, the 1989 deluxe,
    a soundtrack with one verse) belongs under Appears On, not in the
    discography beside their own albums.

    A release is theirs when it is filed under them (its main artist), or
    when they co-lead it (sql_util.co_lead_sql; the Artists list reads the
    same rule): the lead credit on more than half its tracks, shared with
    the album's own artist or backed by a primary album credit. Leading a
    track on someone else's release is a guest: Rampa leads track 8 of
    16BL's dj mix (#2142). Exactly half is a split single: one side each,
    and it stays with the artist credited first (#2003). One the library
    holds no tracks of yet (a provider discography entry) goes by its album
    credit."""
    from .sql_util import co_lead_sql
    group = [int(g) for g in group]
    own = {int(r["id"]) for r in album_rows if r["primary_artist_id"] in group}
    rest = [int(r["id"]) for r in album_rows if int(r["id"]) not in own]
    if not rest:
        return own
    marks = ",".join("?" for _ in group)
    for member in group:
        # an int, inlined: the expression appears three times in the rule
        own.update(int(row[0]) for row in conn.execute(
            f"""SELECT al.id FROM lib2_albums al
                 WHERE al.id IN (SELECT value FROM json_each(?))
                   AND {co_lead_sql(str(int(member)), 'al', 'own')}""",
            (json.dumps(rest),)))
    held = {int(row[0]) for row in conn.execute(
        "SELECT DISTINCT album_id FROM lib2_tracks WHERE album_id IN (SELECT value FROM json_each(?))",
        (json.dumps(rest),))}
    for album_id in rest:
        if album_id not in own and album_id not in held and conn.execute(
                f"SELECT 1 FROM lib2_album_artists WHERE album_id=? AND artist_id IN ({marks})",
                (album_id, *group)).fetchone():
            own.add(album_id)
    return own


def _track_artists(conn, track_id: int) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT ar.id, ar.name, ta.role, ta.position
        FROM lib2_track_artists ta
        JOIN lib2_artists ar ON ar.id = ta.artist_id
        WHERE ta.track_id = ?
        ORDER BY CASE ta.role WHEN 'primary' THEN 0 ELSE 1 END, ta.position, ar.id
        """,
        (track_id,),
    ).fetchall()
    result = []
    for r in rows:
        effective, overrides = project_metadata(
            conn,
            entity_type="artist",
            entity_id=r["id"],
            provider_fields=dict(r),
        )
        result.append({
            "id": r["id"],
            "name": effective["name"],
            "role": r["role"],
            "user_overrides": overrides,
        })
    return result


def _track_artists_many(
    conn, track_ids: List[int],
) -> Dict[int, List[Dict[str, Any]]]:
    """Load and project track credits once for an album result set."""
    if not track_ids:
        return {}
    marks = ",".join("?" for _ in track_ids)
    rows = conn.execute(
        f"""SELECT ta.track_id, ar.id, ar.name, ta.role, ta.position
              FROM lib2_track_artists ta
              JOIN lib2_artists ar ON ar.id=ta.artist_id
             WHERE ta.track_id IN ({marks})
             ORDER BY ta.track_id, CASE ta.role WHEN 'primary' THEN 0 ELSE 1 END, ta.position, ar.id""",
        track_ids,
    ).fetchall()
    projected = project_metadata_many(
        conn,
        entity_type="artist",
        provider_fields={int(row["id"]): dict(row) for row in rows},
    )
    result: Dict[int, List[Dict[str, Any]]] = {
        int(track_id): [] for track_id in track_ids
    }
    for row in rows:
        effective, overrides = projected[int(row["id"])]
        result[int(row["track_id"])].append({
            "id": row["id"],
            "name": effective["name"],
            "role": row["role"],
            "user_overrides": overrides,
        })
    return result


# a download's file name: what follows the last slash or backslash of its
# path (rtrim drops every trailing character that is not one). indexed as
# idx_td_file_name, so it must stay this exact expression
TRACK_DOWNLOAD_FILE_NAME_SQL = (
    "substr(file_path, length(rtrim(file_path,"
    " replace(replace(file_path, '/', ''), '\\', ''))) + 1)")


def _download_provenance_for_path(conn, path: Optional[str], *,
                                  track: Any = None,
                                  album: Optional[Dict[str, Any]] = None,
                                  artists: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Most recent quality/provenance row for a file path, if the old table exists."""
    try:
        row = None
        if path:
            row = conn.execute(
                "SELECT * FROM track_downloads WHERE file_path = ? ORDER BY id DESC LIMIT 1",
                (path,),
            ).fetchone()
            fname = str(path).replace("\\", "/").rsplit("/", 1)[-1]
            if row is None and fname:
                row = conn.execute(
                    "SELECT * FROM track_downloads WHERE file_path LIKE ? OR file_path LIKE ? "
                    "ORDER BY id DESC LIMIT 1",
                    (f"%/{fname}", f"%\\{fname}"),
                ).fetchone()
        if row is not None:
            return dict(row)

        if track is not None:
            for column, value in (
                ("spotify_track_id", track["spotify_id"] if "spotify_id" in track.keys() else None),
                ("musicbrainz_recording_id",
                 track["musicbrainz_id"] if "musicbrainz_id" in track.keys() else None),
                ("isrc", track["isrc"] if "isrc" in track.keys() else None),
            ):
                if not value:
                    continue
                row = conn.execute(
                    f"SELECT * FROM track_downloads WHERE {column} = ? ORDER BY id DESC LIMIT 1",
                    (value,),
                ).fetchone()
                if row is not None:
                    return dict(row)

        title = track["title"] if track is not None and "title" in track.keys() else None
        album_title = album.get("title") if album else None
        artist_names = [a.get("name") for a in (artists or []) if a.get("name")]
        if album and album.get("primary_artist_name"):
            artist_names.append(album["primary_artist_name"])
        unique_artist_names = []
        seen_artists = set()
        for name in artist_names:
            folded = name.casefold()
            if folded not in seen_artists:
                seen_artists.add(folded)
                unique_artist_names.append(name)
        if title:
            candidates: List[List[Tuple[str, Any]]] = []
            for artist_name in unique_artist_names:
                if album_title:
                    candidates.append([
                        ("lower(track_title) = lower(?)", title),
                        ("lower(track_artist) = lower(?)", artist_name),
                        ("lower(track_album) = lower(?)", album_title),
                    ])
                candidates.append([
                    ("lower(track_title) = lower(?)", title),
                    ("lower(track_artist) = lower(?)", artist_name),
                ])
            if album_title:
                candidates.append([
                    ("lower(track_title) = lower(?)", title),
                    ("lower(track_album) = lower(?)", album_title),
                ])
            for candidate in candidates:
                clauses = [part[0] for part in candidate]
                params = [part[1] for part in candidate]
                row = conn.execute(
                    "SELECT * FROM track_downloads WHERE "
                    + " AND ".join(clauses)
                    + " ORDER BY id DESC LIMIT 1",
                    params,
                ).fetchone()
                if row is not None:
                    return dict(row)

        return dict(row) if row else {}
    except Exception:
        return {}


def _download_provenance_many(
    conn,
    tracks: List[Any],
    files: Mapping[int, Dict[str, Any]],
    album: Optional[Dict[str, Any]],
    artists: Mapping[int, List[Dict[str, Any]]],
) -> Dict[int, Dict[str, Any]]:
    """Resolve legacy provenance candidates once for an album track set."""
    if not tracks:
        return {}

    def _values(column: str) -> List[str]:
        values = []
        for track in tracks:
            if column in track.keys() and track[column] not in (None, ""):
                values.append(str(track[column]))
        return sorted(set(values))

    paths = sorted({
        str(file_row["path"])
        for file_row in files.values()
        if file_row.get("path")
    })
    filenames = sorted({
        path.replace("\\", "/").rsplit("/", 1)[-1]
        for path in paths
        if path.replace("\\", "/").rsplit("/", 1)[-1]
    })
    predicates: List[str] = []
    params: List[Any] = []

    def _in(column: str, values: List[str], *, lower: bool = False) -> None:
        if not values:
            return
        marks = ",".join("?" for _ in values)
        predicates.append(
            f"lower({column}) IN ({marks})" if lower else f"{column} IN ({marks})"
        )
        params.extend(value.lower() if lower else value for value in values)

    _in("file_path", paths)
    # the file name, through its index. one "LIKE '%/name'" pair per track
    # read the whole history once per track (0.96 s for a 468-track album on
    # the 300k copy, review 5 perf); the match below wants the exact name
    _in(TRACK_DOWNLOAD_FILE_NAME_SQL, filenames)
    _in("spotify_track_id", _values("spotify_id"))
    _in("musicbrainz_recording_id", _values("musicbrainz_id"))
    _in("isrc", _values("isrc"))
    _in("track_title", _values("title"), lower=True)
    if album and album.get("title"):
        predicates.append("lower(track_album)=lower(?)")
        params.append(album["title"])
    if not predicates:
        return {}
    try:
        candidates = [dict(row) for row in conn.execute(
            "SELECT * FROM track_downloads WHERE "
            + " OR ".join(predicates)
            + " ORDER BY id DESC",
            params,
        ).fetchall()]
    except Exception:
        return {}

    def _fold(value: Any) -> str:
        return str(value or "").casefold()

    result: Dict[int, Dict[str, Any]] = {}
    for track in tracks:
        track_id = int(track["id"])
        file_row = files.get(track_id) or {}
        path = str(file_row.get("path") or "")
        filename = path.replace("\\", "/").rsplit("/", 1)[-1]
        match = next(
            (row for row in candidates if path and row.get("file_path") == path),
            None,
        )
        if match is None and filename:
            match = next(
                (
                    row for row in candidates
                    if str(row.get("file_path") or "").replace("\\", "/").endswith(
                        f"/{filename}"
                    )
                ),
                None,
            )
        if match is None:
            for track_column, download_column in (
                ("spotify_id", "spotify_track_id"),
                ("musicbrainz_id", "musicbrainz_recording_id"),
                ("isrc", "isrc"),
            ):
                value = track[track_column] if track_column in track.keys() else None
                if value:
                    match = next(
                        (
                            row for row in candidates
                            if str(row.get(download_column) or "") == str(value)
                        ),
                        None,
                    )
                if match is not None:
                    break
        if match is None:
            title = _fold(track["title"] if "title" in track.keys() else None)
            album_title = _fold(album.get("title") if album else None)
            artist_names = []
            for artist in artists.get(track_id, []):
                if artist.get("name"):
                    artist_names.append(_fold(artist["name"]))
            if album and album.get("primary_artist_name"):
                artist_names.append(_fold(album["primary_artist_name"]))
            artist_names = list(dict.fromkeys(artist_names))
            for artist_name in artist_names:
                match = next(
                    (
                        row for row in candidates
                        if _fold(row.get("track_title")) == title
                        and _fold(row.get("track_artist")) == artist_name
                        and _fold(row.get("track_album")) == album_title
                    ),
                    None,
                ) if album_title else None
                if match is None:
                    match = next(
                        (
                            row for row in candidates
                            if _fold(row.get("track_title")) == title
                            and _fold(row.get("track_artist")) == artist_name
                        ),
                        None,
                    )
                if match is not None:
                    break
            if match is None and album_title:
                match = next(
                    (
                        row for row in candidates
                        if _fold(row.get("track_title")) == title
                        and _fold(row.get("track_album")) == album_title
                    ),
                    None,
                )
        if match is not None:
            result[track_id] = match
    return result


def _first_present(*values: Any) -> Any:
    for value in values:
        if value not in (None, "", 0):
            return value
    return None


def _bitrate_kbps(value: Any) -> Any:
    if value in (None, "", 0):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return value
    if numeric > 10000:
        numeric = numeric / 1000
    return int(round(numeric))


_NOT_LOADED = object()


def _file_playlists_many(conn, file_ids) -> Dict[int, List[str]]:
    """Playlists each file was saved for (legacy playlist copies), one read."""
    ids = sorted({int(i) for i in file_ids if i is not None})
    found: Dict[int, List[str]] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        for row in conn.execute(
                "SELECT DISTINCT file_id, playlist_name FROM lib2_file_origins "
                f"WHERE playlist_name IS NOT NULL AND file_id IN ({','.join('?' for _ in chunk)}) "
                "ORDER BY playlist_name", chunk):
            found.setdefault(int(row[0]), []).append(row[1])
    return found


def _active_media_server() -> str:
    try:
        from core.settings import config_manager
        return str(config_manager.get_active_media_server() or "").strip().lower()
    except Exception:  # noqa: BLE001 - no server known: the 3.6.1 id still answers
        return ""


def _server_stream_ids_many(conn, tracks: List[Any]) -> Dict[int, Any]:
    """The id the ACTIVE media server knows each track by: its mapping on
    that server, then the row's own server id when it came from that
    server, then the 3.6.1 id (core/search/library_check's order).

    the 3.6.1 id is whatever server the old row came from, frozen at the
    upgrade: a plex ratingKey after a move to navidrome, or a pre-rekey
    navidrome id. handed out as the stream id it played a dead or foreign
    id although the mapping held the right one. review 5 R5-X3-3."""
    active = _active_media_server()
    mapped: Dict[int, Any] = {}
    ids = sorted({int(t["id"]) for t in tracks})
    if active and ids:
        try:
            for row in conn.execute(
                    "SELECT entity_id, server_id FROM lib2_media_server_mappings "
                    "WHERE entity_type='track' AND server_source=? "
                    "AND entity_id IN (SELECT value FROM json_each(?)) "
                    "ORDER BY entity_id, server_library_id",
                    (active, json.dumps(ids))).fetchall():
                if row[1]:
                    mapped.setdefault(int(row[0]), row[1])
        except sqlite3.OperationalError:  # a schema without mappings
            pass
    result: Dict[int, Any] = {}
    for t in tracks:
        keys = set(t.keys())
        own = (t["server_id"] if active and "server_id" in keys and "server_source" in keys
               and str(t["server_source"] or "").strip().lower() == active else None)
        legacy = t["legacy_track_id"] if "legacy_track_id" in keys else None
        result[int(t["id"])] = mapped.get(int(t["id"])) or own or legacy
    return result


def _serialize_track(
    conn,
    t,
    album=None,
    *,
    file_row: Any = _NOT_LOADED,
    artists: Optional[List[Dict[str, Any]]] = None,
    projection: Optional[Tuple[Dict[str, Any], Dict[str, Any]]] = None,
    provenance: Optional[Dict[str, Any]] = None,
    media_server_sources: Optional[List[str]] = None,
    linked_from: Any = _NOT_LOADED,
    findings: Any = None,
    playlists: Optional[Dict[int, List[str]]] = None,
    server_track_id: Any = _NOT_LOADED,
) -> Dict[str, Any]:
    """Build a track dict with linked artists, primary file, and computed status."""
    if server_track_id is _NOT_LOADED:
        server_track_id = _server_stream_ids_many(conn, [t]).get(int(t["id"]))
    if file_row is _NOT_LOADED:
        from core.library2.track_files import primary_file_row
        file_row = primary_file_row(conn, t["id"])
    # §49.6(c): a position with no file of its own may still be on disk — under
    # another release that carries the same recording. Borrow that file rather
    # than drawing a gap the user is invited to re-download.
    if linked_from is _NOT_LOADED:
        linked_from = None
        if not file_row:
            from core.library2.recording_links import reference_owner
            linked_from = reference_owner(conn, t["id"])
            if linked_from:
                borrowed = conn.execute(
                    "SELECT * FROM lib2_track_files WHERE id=?",
                    (linked_from["file_id"],),
                ).fetchone()
                file_row = dict(borrowed) if borrowed else None
    if artists is None:
        artists = _track_artists(conn, t["id"])
    if projection is None:
        projection = project_metadata(
            conn,
            entity_type="track",
            entity_id=t["id"],
            provider_fields=dict(t),
        )
    effective, overrides = projection
    keys = set(t.keys())
    if "effective_wanted" in keys:
        wanted = bool(t["effective_wanted"])
    else:
        wanted_row = conn.execute(
            "SELECT wanted FROM lib2_wanted_tracks "
            f"WHERE profile_id={intent_profile_id()} AND track_id=?",
            (t["id"],),
        ).fetchone()
        wanted = bool(wanted_row["wanted"]) if wanted_row else _scoped_flag(conn, "track", t)
    gaps = compute_metadata_gaps(file_row)
    from core.library2.validation import finding_summary
    findings = finding_summary(conn, file_row, findings)
    validation = _coerce_tags(file_row.get('tags_json')).get('_validation', {}) if file_row else {}
    gaps = list(dict.fromkeys(gaps + [f['title'] or f['finding_type'] for f in findings
                                    if f['category'] == 'metadata' and (f['finding_type'] != 'library_retag' or not gaps)]))
    scan_status = metadata_scan_status(file_row)
    fstat = file_status(file_row, t["canonical_track_id"])
    if linked_from and fstat == "present":
        fstat = "linked"
    file_info = None
    if file_row:
        prov = provenance or {}
        if provenance is None and (
            not file_row["bitrate"]
            or not file_row["sample_rate"]
            or not file_row["bit_depth"]
        ):
            prov = _download_provenance_for_path(
                conn, file_row["path"], track=t, album=album, artists=artists
            )
        bitrate = _bitrate_kbps(file_row["bitrate"])
        sample_rate = file_row["sample_rate"]
        bit_depth = file_row["bit_depth"]
        source = _first_present(file_row["source"], prov.get("source_service"))
        has_rg = False
        has_lyrics = False
        if file_row.get("tags_json"):
            try:
                tags_data = json.loads(file_row["tags_json"]) or {}
                has_rg = any(
                    k in tags_data
                    for k in (
                        "replaygain_track_gain",
                        "replaygain_track_peak",
                        "replaygain_album_gain",
                        "replaygain_album_peak",
                    )
                )
                has_lyrics = bool(
                    tags_data.get("lyrics")
                    or tags_data.get("unsyncedlyrics")
                    or tags_data.get("synced_lyrics")
                    or tags_data.get("syncedlyrics")
                )
            except (AttributeError, TypeError, ValueError):
                has_rg = False
                has_lyrics = False
        pipeline_result = {}
        if file_row.get("pipeline_result_json"):
            try:
                pipeline_result = json.loads(file_row["pipeline_result_json"]) or {}
            except Exception:
                pipeline_result = {}
        file_info = {
            "file_id": file_row["id"],
            "path": file_row["path"],
            # Where the file sits IN THE LIBRARY. `path` stays the authority —
            # it is what the tooltip and the copy button hand back — but the
            # column leading with a root the user configured themselves says
            # nothing, and the same root reaches this table written three ways
            # ('./Transfer', 'Transfer', '/app/Transfer'), so the noise was not
            # even consistent between rows of one album.
            "display_path": library_relative_path(file_row["path"]),
            # Playlists this very file was saved for (legacy playlist copies); passive provenance.
            "playlists": (playlists if playlists is not None
                          else _file_playlists_many(conn, [file_row["id"]])).get(int(file_row["id"]), []),
            "format": file_row["format"],
            "bitrate": bitrate,
            "sample_rate": sample_rate,
            "bit_depth": bit_depth,
            "size": file_row["size"],
            "quality_tier": quality_tier(file_row["format"], bitrate, bit_depth),
            "import_status": file_row["import_status"],
            "verification_status": file_row["verification_status"],
            # Deep-dive A7/C4: AcoustID outcome + compact pipeline detail
            # (AcoustID reason, quality-profile fallback) for the Info-tab
            # lifecycle section — populated by the autolink import callback.
            "acoustid_status": file_row["acoustid_status"],
            "check_findings": [f for f in findings if f['category'] == 'check'],
            "pipeline_result": pipeline_result,
            "source": source,
            "file_state": file_row["file_state"],
            "is_primary": bool(file_row.get("is_primary")),
            "primary_manual": bool(file_row.get("primary_manual")),
            "file_role": file_row.get("file_role") or "master",
            "derived_from_file_id": file_row.get("derived_from_file_id"),
            "acquired_quality_json": file_row.get("acquired_quality_json"),
            "retention_json": file_row.get("retention_json"),
            "has_replaygain": has_rg,
            "has_lyrics": has_lyrics,
        }
    return {
        "id": t["id"],
        "lib2_track_id": t["id"],
        "legacy_track_id": t["legacy_track_id"] if "legacy_track_id" in keys else None,
        # the active server's own id for it, see _server_stream_ids_many
        "server_track_id": server_track_id,
        **pick(effective, "title", "track_number", "disc_number", "duration", "bpm"),
        "explicit": (bool(effective["explicit"]) if effective["explicit"] is not None else None),
        "style": effective["style"],
        "mood": effective["mood"],
        "isrc": t["isrc"],
        "monitored": wanted,
        "quality_profile_id": (
            t["quality_profile_id"] if bool(t["quality_profile_explicit"])
            else (album or {}).get("quality_profile_id")
        ),
        "quality_profile_source": (
            "track" if bool(t["quality_profile_explicit"])
            else (album or {}).get("quality_profile_source", "global")
        ),
        "quality_profile_source_id": (
            t["id"] if bool(t["quality_profile_explicit"])
            else (album or {}).get("quality_profile_source_id")
        ),
        "quality_profile_explicit": bool(t["quality_profile_explicit"]),
        "canonical_track_id": t["canonical_track_id"],
        "artists": artists,
        "file": file_info,
        "file_status": fstat,
        "linked_from": linked_from or None,
        "metadata_gaps": gaps,
        "metadata_scan_status": scan_status,
        "metadata_validation": validation,
        "metadata_findings": [f for f in findings if f['category'] == 'metadata'],
        "media_server_sources": media_server_sources or [],
        "user_overrides": overrides,
    }


def _borrowed_row(links: Dict[int, Dict[str, Any]],
                  borrowed_files: Dict[int, Dict[str, Any]],
                  track_id: int) -> Optional[Dict[str, Any]]:
    """The file row a fileless position borrows, if it borrows one."""
    link = links.get(track_id)
    return borrowed_files.get(int(link["file_id"])) if link else None


def _serialize_tracks(conn, tracks: List[Any], album=None) -> List[Dict[str, Any]]:
    """Serialize an album track set with bounded shared reads."""
    if not tracks:
        return []
    track_ids = [int(track["id"]) for track in tracks]
    from core.library2.track_files import primary_file_rows
    files = primary_file_rows(conn, track_ids)
    # One resolve for the whole table instead of one per fileless row.
    from core.library2.recording_links import reference_owners
    links = reference_owners(conn, [tid for tid in track_ids if not files.get(tid)])
    borrowed_files: Dict[int, Dict[str, Any]] = {}
    if links:
        file_ids = sorted({int(link["file_id"]) for link in links.values()})
        marks = ",".join("?" for _ in file_ids)
        borrowed_files = {
            int(row["id"]): dict(row)
            for row in conn.execute(
                f"SELECT * FROM lib2_track_files WHERE id IN ({marks})",
                tuple(file_ids),
            ).fetchall()
        }
    artists = _track_artists_many(conn, track_ids)
    projections = project_metadata_many(
        conn,
        entity_type="track",
        provider_fields={int(track["id"]): dict(track) for track in tracks},
    )
    needs_provenance = [
        track for track in tracks
        if (file_row := files.get(int(track["id"])))
        and (
            not file_row.get("bitrate")
            or not file_row.get("sample_rate")
            or not file_row.get("bit_depth")
        )
    ]
    provenance = _download_provenance_many(
        conn,
        needs_provenance,
        files,
        album,
        artists,
    )
    media_sources = _media_server_sources_many(conn, "track", track_ids)
    stream_ids = _server_stream_ids_many(conn, tracks)
    from core.library2.validation import linked_findings_many
    findings_by_file = linked_findings_many(conn, [*files.values(), *borrowed_files.values()])
    playlists_by_file = _file_playlists_many(
        conn, [f["id"] for f in [*files.values(), *borrowed_files.values()]])
    serialized = [
        _serialize_track(
            conn,
            track,
            album,
            file_row=(files.get(int(track["id"]))
                      or _borrowed_row(links, borrowed_files, int(track["id"]))),
            linked_from=(None if files.get(int(track["id"]))
                         else links.get(int(track["id"]))),
            artists=artists.get(int(track["id"]), []),
            projection=projections[int(track["id"])],
            provenance=provenance.get(int(track["id"]), {}),
            media_server_sources=media_sources.get(int(track["id"]), []),
            findings=findings_by_file.get((files.get(int(track['id'])) or _borrowed_row(links, borrowed_files, int(track['id'])) or {}).get('id'), []),
            playlists=playlists_by_file,
            server_track_id=stream_ids.get(int(track["id"])),
        )
        for track in tracks
    ]
    marks = ",".join("?" for _ in track_ids)
    file_counts = {
        int(row["track_id"]): int(row["file_count"])
        for row in conn.execute(
            f"""SELECT track_id, COUNT(*) AS file_count
                  FROM lib2_track_files
                 WHERE track_id IN ({marks})
                   AND COALESCE(file_state,'active')<>'deleted'{{owner}}
                 GROUP BY track_id""".replace(
                     "{owner}", owner_clause(column="owner_profile_id")),
            tuple(track_ids),
        ).fetchall()
    }
    for item in serialized:
        item["file_count"] = file_counts.get(int(item["id"]), 0) if item.get("id") else 0
    return serialized


def _missing_track_placeholder(track_number: int, *, disc_number: int = 1,
                               album=None, title: Optional[str] = None) -> Dict[str, Any]:
    """Expected-but-not-owned track row, mirroring Lidarr's missing rows."""
    artists = []
    if album and album.get("primary_artist_id") and album.get("primary_artist_name"):
        artists.append({
            "id": album["primary_artist_id"],
            "name": album["primary_artist_name"],
            "role": "primary",
        })
    return {
        "id": None,
        "title": title,
        "track_number": track_number,
        "disc_number": disc_number,
        "duration": None,
        "bpm": None,
        "explicit": None,
        "popular": False,
        "popular_source": None,
        "style": None,
        "mood": None,
        "isrc": None,
        "monitored": bool(album["monitored"]) if album and "monitored" in album else False,
        "quality_profile_id": album["quality_profile_id"] if album and "quality_profile_id" in album else None,
        "quality_profile_source": (
            album.get("quality_profile_source", "global") if album else "global"
        ),
        "quality_profile_source_id": (
            album.get("quality_profile_source_id") if album else None
        ),
        "quality_profile_explicit": False,
        "canonical_track_id": None,
        "artists": artists,
        "file": None,
        "file_status": "missing",
        "metadata_gaps": [],
        "media_server_sources": [],
        "is_missing": True,
    }


def _apply_quality_verdicts(conn, tracks: List[Dict[str, Any]]) -> int:
    """Set meets_profile / upgrade_candidate / quality_issue on serialized
    tracks; returns how many have an upgrade available."""
    # Evaluate each present file against its effective Track→Album→Artist→
    # Global profile.  A track override must affect both the profile shown in
    # the row and its upgrade badge; evaluating the entire album against the
    # album profile made those two UI statements contradict each other.
    from core.library2.quality_eval import evaluate_file, profile_targets, quality_issue
    profile_ids = sorted({
        int(t["quality_profile_id"])
        for t in tracks if t.get("quality_profile_id") is not None
    })
    profile_rows: Dict[int, Dict[str, Any]] = {}
    if profile_ids:
        marks = ",".join("?" for _ in profile_ids)
        profile_rows = {
            int(row["id"]): dict(row)
            for row in conn.execute(
                f"SELECT * FROM quality_profiles WHERE id IN ({marks})",
                tuple(profile_ids),
            ).fetchall()
        }
    upgrades_available = 0
    for t in tracks:
        if t.get("file") and t["file_status"] != "missing":
            targets, upgrade_policy, cutoff_index = profile_targets(
                profile_rows.get(int(t["quality_profile_id"]))
                if t.get("quality_profile_id") is not None else None
            )
            ev = evaluate_file(t["file"], targets, upgrade_policy, cutoff_index)
            t["quality_issue"] = quality_issue(
                t["file"], profile_rows.get(int(t["quality_profile_id"]))
                if t.get("quality_profile_id") is not None else {},
            )
            t["meets_profile"] = ev["meets_profile"]
            candidate = ev["upgrade_candidate"]
            t["upgrade_candidate"] = (
                None if candidate is None
                else bool(t["monitored"] and candidate)
            )
            if t["upgrade_candidate"] is True:
                upgrades_available += 1
        else:
            t["meets_profile"] = None
            t["upgrade_candidate"] = False
            t["quality_issue"] = None
    return upgrades_available


def get_album(conn, album_id: int) -> Optional[Dict[str, Any]]:
    """Album/single detail: header + track table with per-track status."""
    al = conn.execute("SELECT * FROM lib2_albums WHERE id = ?", (album_id,)).fetchone()
    if al is None:
        return None
    album_effective, album_overrides = project_metadata(
        conn,
        entity_type="release_group",
        entity_id=al["id"],
        provider_fields=dict(al),
    )
    album_profile = _quality_profile_assignment(conn, "albums", al["id"])
    qp = conn.execute(
        "SELECT * FROM quality_profiles WHERE id = ?", (album_profile["id"],)
    ).fetchone()
    artist = conn.execute(
        "SELECT id, name FROM lib2_artists WHERE id = ?", (al["primary_artist_id"],)
    ).fetchone()
    track_rows = conn.execute(
        f"""SELECT t.*, COALESCE(w.wanted, {monitored_sql("track", "t")}) AS effective_wanted
             FROM lib2_tracks t
             LEFT JOIN lib2_wanted_tracks w
                    ON w.track_id=t.id AND w.profile_id={intent_profile_id()}
            WHERE t.album_id = ?
            ORDER BY t.disc_number, t.track_number, t.id""",
        (album_id,),
    ).fetchall()
    album_for_tracks = album_effective
    album_for_tracks["quality_profile_id"] = album_profile["id"]
    album_for_tracks["quality_profile_source"] = album_profile["source"]
    album_for_tracks["quality_profile_source_id"] = album_profile["source_id"]
    if artist:
        artist_effective, _artist_overrides = project_metadata(
            conn,
            entity_type="artist",
            entity_id=artist["id"],
            provider_fields=dict(artist),
        )
        album_for_tracks["primary_artist_name"] = artist_effective["name"]
        album_for_tracks["primary_artist_id"] = artist["id"]
    tracks = _serialize_tracks(conn, track_rows, album_for_tracks)
    # #2144: the album's hits, from the last.fm playcount already on the rows.
    # last.fm's numbers, or listenbrainz's when last.fm knows too little
    from core.library2.track_popularity import popular_for_rows
    popular, popular_source = popular_for_rows(track_rows)
    for t in tracks:
        t["popular"] = t.get("id") in popular
        t["popular_source"] = popular_source if t["popular"] else None
    present_count = sum(1 for t in tracks if t["file_status"] != "missing")

    upgrades_available = _apply_quality_verdicts(conn, tracks)

    # Lidarr keeps expected missing recordings visible in the track table. When
    # we only know the album's expected size, expose those slots as missing rows
    # without pretending we know their title or tag gaps.
    expected = al["expected_track_count"] or 0
    known_count = len(tracks)
    total = max(expected, known_count, present_count)
    known_numbers = {
        (t.get("disc_number") or 1, t.get("track_number"))
        for t in tracks
        if t.get("track_number") is not None
    }
    # Slots for the missing tracks. When the album's canonical tracklist is
    # cached (core/library2/completeness.py) the slots come from it — with the
    # real title AND disc number, so multi-disc albums don't get colliding
    # disc-1 placeholders. Without a tracklist, fall back to a numeric loop.
    tl_entries: List[Dict[str, Any]] = []
    try:
        tl_raw = al["tracklist_json"] if "tracklist_json" in al.keys() else None
        for entry in (json.loads(tl_raw) if tl_raw else []):
            num = entry.get("track_number")
            if num:
                tl_entries.append({
                    "track_number": int(num),
                    "disc_number": int(entry.get("disc_number") or 1),
                    "title": entry.get("title"),
                })
    except (ValueError, TypeError):
        tl_entries = []
    if total > known_count:
        if tl_entries:
            for entry in tl_entries:
                key = (entry["disc_number"], entry["track_number"])
                if key not in known_numbers:
                    tracks.append(_missing_track_placeholder(
                        entry["track_number"], disc_number=entry["disc_number"],
                        album=album_for_tracks, title=entry.get("title")))
        else:
            for number in range(1, total + 1):
                if (1, number) not in known_numbers:
                    tracks.append(_missing_track_placeholder(number, album=album_for_tracks))
    tracks.sort(key=lambda t: (t.get("disc_number") or 1, t.get("track_number") or 0,
                              t.get("id") or 0))

    origin = "library"
    try:
        origin = al["origin"] or "library"
    except (IndexError, KeyError):
        pass

    return {
        "id": al["id"],
        **pick(album_effective, "title", "album_type", "release_date", "year", "image_url"),
        "genres": _json_list(album_effective["genres"]),
        "explicit": (
            bool(album_effective["explicit"]) if album_effective["explicit"] is not None else None
        ),
        "label": album_effective["label"],
        "style": album_effective["style"],
        "mood": album_effective["mood"],
        "monitored": _scoped_flag(conn, "album", al),
        "origin": origin,
        "quality_profile": _quality_profile_dict(qp),
        "quality_profile_source": album_profile["source"],
        "quality_profile_source_id": album_profile["source_id"],
        "quality_profile_explicit": album_profile["source"] == "album",
        "primary_artist": {
            "id": artist["id"],
            "name": album_for_tracks["primary_artist_name"],
        } if artist else None,
        "tracks": tracks,
        "track_count": total,
        "tracks_present": present_count,
        # Same rule as the album list: only a track you still want counts as
        # missing, plus the slots the provider promised that have no row yet
        # (those have no monitored flag of their own — the album's answers).
        #
        # ARCH-02: the placeholders for those promised slots were appended to
        # `tracks` above and inherit the album's monitored flag, so on a
        # monitored album the sum already counted them and `total - known_count`
        # counted them a second time — two expected tracks with no rows yet
        # reported four missing, more missing than the album has. `id is None`
        # is what makes a row a placeholder; only real rows belong in the sum.
        "tracks_missing": sum(
            1 for t in tracks
            if t.get("id") is not None
            and t["file_status"] == "missing" and t.get("monitored")
        ) + max(0, total - known_count),
        # I8: disk-space roll-up — sum of each present track's primary file.
        "total_size_bytes": sum(
            t["file"]["size"] or 0 for t in tracks if t.get("file") and t["file"].get("size")
        ),
        "upgrades_available": upgrades_available,
        "tracklist_sync": {
            "status": al["tracklist_status"],
            "attempts": al["tracklist_attempts"],
            "error": al["tracklist_error"],
            "retry_at": al["tracklist_retry_at"],
        },
        "user_overrides": album_overrides,
    }


def get_track(conn, track_id: int) -> Optional[Dict[str, Any]]:
    """Single-track detail incl. linked album + artists + file + status."""
    t = conn.execute(
        f"""SELECT t.*, COALESCE(w.wanted, {monitored_sql("track", "t")}) AS effective_wanted
             FROM lib2_tracks t
             LEFT JOIN lib2_wanted_tracks w
                    ON w.track_id=t.id AND w.profile_id={intent_profile_id()}
            WHERE t.id = ?""",
        (track_id,),
    ).fetchone()
    if t is None:
        return None
    album = conn.execute("SELECT * FROM lib2_albums WHERE id = ?", (t["album_id"],)).fetchone()
    album_effective = None
    album_overrides: Dict[str, Any] = {}
    if album:
        album_effective, album_overrides = project_metadata(
            conn,
            entity_type="release_group",
            entity_id=album["id"],
            provider_fields=dict(album),
        )
    data = _serialize_track(conn, t, album_effective)
    data["album"] = {
        "id": album["id"],
        "title": album_effective["title"],
        "album_type": album_effective["album_type"],
        "user_overrides": album_overrides,
    } if album else None
    return data


def list_quality_profiles(conn) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM quality_profiles ORDER BY is_default DESC, id"
    ).fetchall()
    return [_quality_profile_dict(row) for row in rows if row is not None]


def track_versions(conn, track_id: int) -> Optional[List[Dict[str, Any]]]:
    """Every file of a track, each serialized as the track itself with that
    file in it -- quality, checks, tags and profile verdict per version, for
    the rows a "2 versions" label expands into. Primary first."""
    t = conn.execute(
        f"""SELECT t.*, COALESCE(w.wanted, {monitored_sql("track", "t")}) AS effective_wanted
             FROM lib2_tracks t
             LEFT JOIN lib2_wanted_tracks w
                    ON w.track_id=t.id AND w.profile_id={intent_profile_id()}
            WHERE t.id = ?""",
        (track_id,),
    ).fetchone()
    if t is None:
        return None
    album = None
    al = conn.execute("SELECT * FROM lib2_albums WHERE id = ?", (t["album_id"],)).fetchone()
    if al:
        album, _overrides = project_metadata(
            conn, entity_type="release_group", entity_id=al["id"], provider_fields=dict(al))
        profile = _quality_profile_assignment(conn, "albums", al["id"])
        album.update(quality_profile_id=profile["id"], quality_profile_source=profile["source"],
                     quality_profile_source_id=profile["source_id"])
    rows = conn.execute(
        f"SELECT * FROM lib2_track_files WHERE track_id=? "
        f"AND COALESCE(file_state,'active')<>'deleted'{owner_clause(column='owner_profile_id')} "
        f"ORDER BY {primary_order()}",
        (int(track_id),),
    ).fetchall()
    playlists_by_file = _file_playlists_many(conn, [row["id"] for row in rows])
    stream_id = _server_stream_ids_many(conn, [t]).get(int(t["id"]))
    versions = [_serialize_track(conn, t, album, file_row=dict(row), linked_from=None,
                                 playlists=playlists_by_file, server_track_id=stream_id)
                for row in rows]
    _apply_quality_verdicts(conn, versions)
    return versions


__all__ = ["legacy_api_artists_page", "list_artists", "list_artist_track_files",
           "get_artist", "get_album", "get_track", "track_versions", "list_quality_profiles"]
