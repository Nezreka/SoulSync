"""What the library knows about an artist, for naming templates (#1859).

two artists can share a name (nirvana the us band, nirvana the uk band) and
land in one folder. musicbrainz tells them apart with a disambiguation note,
a country and tags. this reads those from what enrichment already stored (the
lib2_artists row and the cached musicbrainz artist payload).

an artist enrichment hasn't reached yet (a new artist in a bulk import) is
asked of musicbrainz once, the same way enrichment would ask, picking among
same-named artists by the album being imported. without that the first
albums landed in "J. Cole" and the rest in "J. Cole (US rapper and
producer)" once enrichment caught up mid-import (#1953, #1954).
"""

from __future__ import annotations

import json
import threading
import time
from typing import Optional

from utils.logging_config import get_logger

logger = get_logger("imports.artist_facts")

_EMPTY = {"disambiguation": "", "country": "", "genre": "", "clash": False}
_CACHE_TTL = 30.0
_cache: dict = {}
_cache_lock = threading.Lock()

# the musicbrainz ask for an artist the library hasn't enriched yet. off in
# tests (tests/conftest.py). one ask per name per hour, hit or miss, so an
# import of 40 albums asks once and a musicbrainz outage doesn't slow every track
ONLINE_LOOKUP = True
_ONLINE_TTL = 3600.0
_online: dict = {}  # name casefold -> (asked at, mbid or "")


def _get_db():
    from database.music_database import get_database
    return get_database()


def _resolve_mbid(cursor, name: str, mbid: str, source: str, source_id: str) -> str:
    """the artist's musicbrainz id: given, else via the source's artist id,
    else by name when the name belongs to only one musicbrainz artist."""
    if mbid:
        # a compilation's context can name a track artist while carrying the
        # album artist's id: only trust the id when it is this name's
        cursor.execute("SELECT name FROM lib2_artists WHERE musicbrainz_id = ? LIMIT 1", (mbid,))
        row = cursor.fetchone()
        if not row or str(row[0] or "").casefold() == name.casefold():
            return mbid
    if source and source_id:
        # lib2: spotify has its column, every other source sits in external_ids
        from core.library2.provider_ids import external_id_sql, normalize_provider_name
        provider = normalize_provider_name(source)
        column = ("spotify_id" if provider == "spotify"
                  else external_id_sql("external_ids", provider)
                  if provider and provider.isalnum() else None)
        if column:
            try:
                cursor.execute(
                    f"SELECT name, musicbrainz_id FROM lib2_artists WHERE {column} = ? "  # noqa: S608 - column from a fixed map
                    "AND musicbrainz_id IS NOT NULL AND musicbrainz_id != '' LIMIT 1",
                    (str(source_id),))
                row = cursor.fetchone()
                # an id that points at someone else isn't this artist
                if row and str(row[0] or "").casefold() == name.casefold():
                    return str(row[1])
            except Exception as e:  # noqa: BLE001 - an old schema just means no id route
                logger.debug("artist id lookup failed: %s", e)
    ids = _mbids_named(cursor, name)
    return ids[0] if len(ids) == 1 else ""


def _match_online(name: str, album: str, source: str = "", source_id: str = "") -> str:
    """the musicbrainz id enrichment would give this artist, asked now.
    match_artist caches the search result (disambiguation and country
    included) under that id, which is what _lookup reads next."""
    if not ONLINE_LOOKUP or not album:
        return ""
    # keyed by name alone, the second of two same-named artists got the first
    # one's id (review 5 W3-TD-5). the source's artist id says which artist
    # it is, so one artist across a bulk import is still asked once; without
    # one, the album is what picks the artist
    key = ((name.casefold(), "id", source, source_id) if source and source_id
           else (name.casefold(), "album", album.casefold()))
    now = time.monotonic()
    with _cache_lock:
        asked = _online.get(key)
        if asked and now - asked[0] < _ONLINE_TTL:
            return asked[1]
    try:
        from core.musicbrainz_service import get_musicbrainz_service
        match = get_musicbrainz_service().match_artist(name, owned_titles=[album])
        mbid = str((match or {}).get("mbid") or "")
    except Exception as e:  # noqa: BLE001 - naming must never fail over a lookup
        logger.debug("musicbrainz artist ask failed for %r: %s", name, e)
        mbid = ""
    with _cache_lock:
        if len(_online) > 2048:
            _online.clear()
        _online[key] = (now, mbid)
    return mbid


def _mbids_named(cursor, name: str) -> list:
    # the catalogue's own key, through its index (review 5 R5-D-4: NOCASE
    # range-scanned every artist). LOWER() folded A-Z only and no #2321 mark
    from core.library2.artist_lookup import artist_ids_named
    ids = artist_ids_named(cursor, name, where="musicbrainz_id IS NOT NULL AND musicbrainz_id != ''")
    if not ids:
        return []
    rows = cursor.execute(
        f"SELECT DISTINCT musicbrainz_id FROM lib2_artists WHERE id IN ({','.join('?' * len(ids))})",
        ids).fetchall()
    return [str(r[0]) for r in rows]


def _first_genre(cursor, mbid: str, payload: dict) -> str:
    try:
        cursor.execute(
            "SELECT genres FROM lib2_artists WHERE musicbrainz_id = ? "
            "AND COALESCE(genres, '') NOT IN ('', '[]') LIMIT 1", (mbid,))
        row = cursor.fetchone()
        genres = json.loads(row[0]) if row and row[0] else []
        if isinstance(genres, list):
            for genre in genres:
                if isinstance(genre, str) and genre.strip():
                    return genre.strip().title()
    except Exception as e:  # noqa: BLE001 - a malformed genres column falls through to tags
        logger.debug("artist genres unreadable: %s", e)
    tags = [t for t in (payload.get("tags") or []) if isinstance(t, dict) and t.get("name")]
    tags.sort(key=lambda t: (-int(t.get("count") or 0), t["name"]))
    return tags[0]["name"].strip().title() if tags else ""


def _country(payload: dict) -> str:
    country = str(payload.get("country") or "").strip().upper()
    if len(country) == 2:
        return country
    area = payload.get("area") if isinstance(payload.get("area"), dict) else {}
    codes = area.get("iso-3166-1-codes") or []
    return str(codes[0]).upper() if codes else ""


def _lookup(name: str, mbid: str, source: str, source_id: str, album: str = "") -> dict:
    db = _get_db()
    conn = db._get_connection()
    try:
        cursor = conn.cursor()
        mbid = _resolve_mbid(cursor, name, mbid, source, source_id)
        if not mbid:
            conn.close()  # not held across a network call
            conn = None
            mbid = _match_online(name, album, source, source_id)
            if not mbid:
                return dict(_EMPTY)
            conn = db._get_connection()
            cursor = conn.cursor()
        payload = {}
        cursor.execute(
            "SELECT metadata_json FROM musicbrainz_cache WHERE entity_type = 'artist' "
            "AND musicbrainz_id = ? AND metadata_json IS NOT NULL LIMIT 1", (mbid,))
        row = cursor.fetchone()
        if row and row[0]:
            try:
                loaded = json.loads(row[0])
                payload = loaded if isinstance(loaded, dict) else {}
            except (TypeError, ValueError):
                payload = {}
        others = [m for m in _mbids_named(cursor, name) if m != mbid]
        return {
            "disambiguation": str(payload.get("disambiguation") or "").strip(),
            "country": _country(payload),
            "genre": _first_genre(cursor, mbid, payload),
            "clash": bool(others),
        }
    finally:
        if conn is not None:
            conn.close()


def artist_facts(name, *, mbid=None, source=None, source_id=None, album=None) -> dict:
    """``{disambiguation, country, genre, clash}`` for an artist, empty when
    neither the library nor musicbrainz knows. ``clash`` is True when another
    musicbrainz artist in the library has the same name. ``album`` is what
    picks the right one of several same-named artists when musicbrainz is asked."""
    name = str(name or "").strip()
    if not name:
        return dict(_EMPTY)
    # the album is part of the key: it picks between same-named artists when
    # musicbrainz is asked (review 5 W3-TD-5)
    key = (name.casefold(), str(mbid or ""), str(source or ""), str(source_id or ""),
           str(album or "").strip().casefold())
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < _CACHE_TTL:
            return dict(hit[1])
    try:
        facts = _lookup(name, str(mbid or ""), str(source or ""), str(source_id or ""),
                        str(album or "").strip())
    except Exception as e:  # noqa: BLE001 - naming must never fail over a lookup
        logger.debug("artist facts lookup failed for %r: %s", name, e)
        facts = dict(_EMPTY)
    with _cache_lock:
        if len(_cache) > 2048:
            _cache.clear()
        _cache[key] = (now, facts)
    return dict(facts)


def info_chain(facts: dict) -> str:
    """the first thing that tells this artist apart: the disambiguation
    note, else the country, else the genre."""
    return facts.get("disambiguation") or facts.get("country") or facts.get("genre") or ""


def composite_chain(facts: dict) -> str:
    """the disambiguation note, else country and genre together ("US Rock"),
    else whichever of the two exists (QT3496's addon to #1859)."""
    if facts.get("disambiguation"):
        return facts["disambiguation"]
    return " ".join(part for part in (facts.get("country"), facts.get("genre")) if part)


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
        _online.clear()


__all__ = ["artist_facts", "info_chain", "composite_chain", "clear_cache"]
