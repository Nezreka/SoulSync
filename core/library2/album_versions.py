"""Other versions of an album: list a release's editions and switch to one (#2145).

picard's "other versions" menu, on the library album page. the editions come
from where they already live:

- musicbrainz: every release in the album's release group (one browse call).
  that is what an edition is there: country, label, format, track count.
- the primary metadata source: the artist's releases with the same title
  ("Good Time", "Good Time (Deluxe)"), from one artist-albums call.

#2978: the artist can be the part that is wrong (a soundtrack under whoever
sings first, a shared release under half its credit), and then neither the
artist's releases nor a search held to the artist has the right one. so where
the artist has none, the releases the album's own songs are on are listed (an
isrc needs no artist and no title), and the others of the title; a search
lists the artist's releases first and everybody else's after them, each with
whose it is. picking one of somebody else's files the album under them.

switching is not a new path. it is the manual album match the Matched via
chips already do (#758): the release id is set and pinned, so the tracklist,
completeness, track-number repair and reorganize all read the picked edition.
the files are not touched here; Preview Retag and Rename / Organize do that
from the pinned release, same as after any manual match.

#2178: the album row takes the picked edition's title, type, date and track
count too. before, the picker marked "Country Grammar" current on a row still
called "(Hot S**t) Country Grammar" and filed as an EP. and when another album
of the artist already is that edition (one copy of an album split over two
rows), picking it offers to merge the two. moving the id across left the
split where it was.

provider calls are cached for an hour so reopening the picker is free.
"""

from __future__ import annotations

import json
import re
import threading
import time
from contextlib import closing
from typing import Any, Callable, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.album_versions")

CACHE_TTL_SECONDS = 3600
_CACHE_MAX = 256
#: how many of the album's songs are looked up to find the release they are on
SONGS_ASKED = 3
#: releases of somebody else a title search may add to the list
OTHERS_LISTED = 10
_cache: Dict[tuple, tuple] = {}
_cache_lock = threading.Lock()


def _cached(key: tuple, fetch: Callable[[], Any]) -> Any:
    """``fetch()`` once per key per hour. failures are not cached."""
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
    value = fetch()
    if value is None:
        return None
    with _cache_lock:
        if len(_cache) >= _CACHE_MAX:
            _cache.clear()
        _cache[key] = (now + CACHE_TTL_SECONDS, value)
    return value


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _attr(obj: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        value = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
        if value not in (None, "", [], {}):
            return value
    return default


def _title_key(text: Any) -> str:
    """title with bracketed qualifiers and edition words dropped. non latin
    titles keep their letters (the resolver's key drops them to nothing)."""
    from core.imports.reassign_album import normalize_title
    from core.metadata.canonical_resolver import _release_name_key
    key = _release_name_key(str(text or ""))
    if key:
        return key
    return normalize_title(re.sub(r"[\(\[].*?[\)\]]", " ", str(text or "")))


def same_title(a: Any, b: Any) -> bool:
    left, right = _title_key(a), _title_key(b)
    return bool(left) and left == right


def _artist_names(item: Any) -> List[str]:
    raw = _attr(item, "artists", default=None)
    names: List[str] = []
    if isinstance(raw, (list, tuple)):
        for entry in raw:
            name = entry.get("name") if isinstance(entry, dict) else entry
            if name:
                names.append(str(name))
    single = _attr(item, "artist", "artist_name", default=None)
    if isinstance(single, str) and single:
        names.append(single)
    return names


def _same_artist(item: Any, artist_name: str) -> bool:
    from core.imports.reassign_album import normalize_title
    want = normalize_title(artist_name)
    if not want:
        return True
    names = _artist_names(item)
    if not names:
        return True  # nothing to compare: the search was already by artist
    # a credit string is split into its people: "drake feat. wizkid" is drake,
    # "drake bell" is not. an album filed under a whole credit ("a & b") is
    # the release that names them all, one by one
    parts = {normalize_title(p) for n in names for p in (n, *_CREDIT_SPLIT.split(n))}
    people = {normalize_title(p) for p in _CREDIT_SPLIT.split(artist_name)} - {""}
    return want in parts or (len(people) > 1 and people <= parts)


_CREDIT_SPLIT = re.compile(
    r"\s*(?:,|&|;|/|\+|\bfeat\.?|\bft\.?|\bfeaturing\b|\bwith\b|\bx\b|\band\b)\s*", re.IGNORECASE)


def _by(item: Any, artist_name: str) -> Optional[str]:
    """whose release it is, when it isn't the album's artist's"""
    names = list(dict.fromkeys(_artist_names(item)))
    return ", ".join(names) if names and not _same_artist(item, artist_name) else None


def version_row(source: str, item: Any, current_ids: Dict[str, str], *,
                artist_name: str = "", songs: int = 0) -> Optional[Dict[str, Any]]:
    """one provider release as a picker row. ``by``: whose it is, None for the
    album's own artist. ``songs``: how many of the album's songs looked up by
    isrc are on it."""
    release_id = _attr(item, "id", "album_id")
    if not release_id:
        return None
    date = str(_attr(item, "release_date", "date", default="") or "")
    year = _attr(item, "year", default=None) or (date[:4] if date[:4].isdigit() else None)
    try:
        tracks = int(_attr(item, "total_tracks", "track_count", "nb_tracks", default=0) or 0)
    except (TypeError, ValueError):
        tracks = 0
    return {
        "source": source,
        "id": str(release_id),
        "title": str(_attr(item, "name", "title", default="") or ""),
        "date": date or None,
        "year": int(year) if str(year or "").isdigit() else None,
        "track_count": tracks or None,
        "label": _attr(item, "label", default=None),
        "country": _attr(item, "country", default=None),
        "format": _attr(item, "format", default=None),
        "disambiguation": _attr(item, "disambiguation", default=None),
        "status": _attr(item, "status", default=None),
        "album_type": _attr(item, "album_type", default=None),
        "image_url": _attr(item, "image_url", default=None),
        "current": str(current_ids.get(source) or "") == str(release_id),
        "by": _by(item, artist_name) if artist_name else None,
        "songs": int(songs),
    }


def _song_codes(conn: Any, album_id: int) -> List[str]:
    """isrcs of the album's songs, those with a file first"""
    from core.discovery.isrc_match import clean_isrc
    codes: List[str] = []
    for row in conn.execute(
            "SELECT t.isrc FROM lib2_tracks t WHERE t.album_id=? AND COALESCE(t.isrc,'')<>''"
            " ORDER BY EXISTS(SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id"
            "  AND COALESCE(f.file_state,'active')='active') DESC,"
            " COALESCE(t.disc_number,1), t.track_number, t.id", (int(album_id),)):
        code = clean_isrc(row[0])
        if code and code not in codes:
            codes.append(code)
    return codes[:SONGS_ASKED]


def album_facts(conn: Any, album_id: int) -> Optional[Dict[str, Any]]:
    """what the picker needs to know about the album row."""
    from core.library2.editions import album_release_ids
    from core.library2.provider_ids import provider_only, source_ids_from_values

    row = conn.execute(
        "SELECT al.*, ar.name AS artist_name, ar.spotify_id AS artist_spotify_id,"
        " ar.musicbrainz_id AS artist_musicbrainz_id, ar.external_ids AS artist_external_ids"
        " FROM lib2_albums al LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id"
        " WHERE al.id = ?", (int(album_id),)).fetchone()
    if row is None:
        return None
    keys = row.keys()
    artist_ids = provider_only(source_ids_from_values(
        spotify_id=row["artist_spotify_id"], musicbrainz_id=row["artist_musicbrainz_id"],
        external_ids=row["artist_external_ids"]))
    track_count = None
    for column in ("expected_track_count", "track_count"):
        if column in keys and row[column]:
            track_count = int(row[column])
            break
    pinned = None
    if "canonical_locked" in keys and row["canonical_locked"] and row["canonical_source"]:
        pinned = {"source": str(row["canonical_source"]).lower(),
                  "id": str(row["canonical_album_id"] or "")}
    return {
        "id": int(row["id"]),
        "title": row["title"] or "",
        "artist_name": row["artist_name"] or "",
        "artist_ids": artist_ids,
        "release_ids": provider_only(album_release_ids(row)),
        "release_group_id": (row["musicbrainz_release_group_id"]
                             if "musicbrainz_release_group_id" in keys else None) or None,
        "track_count": track_count,
        "pinned": pinned,
        "song_codes": _song_codes(conn, album_id),
    }


# --- default provider calls (tests inject their own) -------------------------

def _mb_search_client():
    from core.metadata.registry import get_musicbrainz_client
    return get_musicbrainz_client()


def fetch_release_group_editions(release_group_id: str, artist_name: str) -> Optional[list]:
    client = _mb_search_client()
    if client is None or not hasattr(client, "release_group_editions"):
        return None
    return client.release_group_editions(release_group_id, artist_name) or []


def fetch_release_group_id(release_id: str) -> Optional[str]:
    from core.metadata.art_lookup import _resolve_release_group_mbid
    return _resolve_release_group_mbid(release_id)


def fetch_artist_albums(source: str, artist_id: str, artist_name: str) -> Optional[list]:
    from core.metadata.album_tracks import get_artist_albums_for_source
    return get_artist_albums_for_source(source, artist_id, artist_name,
                                        album_type="album,single", limit=200)


def search_source_albums(source: str, artist: str, text: str) -> Optional[list]:
    """the source's releases for ``text``: ``artist``'s, or anybody's when it
    is empty"""
    from core.metadata.registry import get_client_for_source
    client = get_client_for_source(source)
    if client is None or not hasattr(client, "search_albums"):
        return None
    if source == "musicbrainz":
        if artist:
            # musicbrainz reads "artist - title" as a structured query
            return client.search_albums(f"{artist} - {text}", limit=20) or []
        # the text is a title, or has an artist in it too ("queen jazz")
        return client.search_releases_by_title(text, limit=20) or client.search_albums(text, limit=20) or []
    query = f"{artist} {text}".strip()
    if source == "spotify":
        # never another source's releases: their ids would be pinned as
        # spotify's. without an account it finds albums through their artist
        return client.search_albums(query, limit=20, allow_fallback=False, artist=artist, album=text) or []
    return client.search_albums(query, limit=20) or []


def fetch_song_releases(source: str, isrc: str) -> Optional[list]:
    """the source's releases the song of this isrc is on"""
    from core.discovery.isrc_match import releases_with
    from core.metadata.registry import get_client_for_source
    return releases_with(isrc, source, get_client_for_source(source))


def primary_source() -> str:
    from core.metadata.registry import get_primary_source
    return str(get_primary_source() or "").lower()


def _source_label(source: str) -> str:
    try:
        from core.metadata.registry import get_metadata_source_label
        return get_metadata_source_label(source) or source
    except Exception as exc:  # noqa: BLE001 - a label is cosmetic
        logger.debug("no label for %s: %s", source, exc)
        return source


def _sort(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(rows, key=lambda r: (not r["current"], r["date"] or "9999", r["track_count"] or 9999))


def _elsewhere(source: str, facts: Dict[str, Any], song_releases: Callable[[str, str], Optional[list]],
               search: Callable[[str, str, str], Optional[list]]) -> List[Dict[str, Any]]:
    """the album's versions found without its artist (#2978), as picker rows:
    first the releases its own songs are on (one song alone is on any number
    of compilations, so that one's title has to agree; two songs need no
    title), then others of the title. those of the people the songs named,
    when they named any: a "Greatest Hits" has many owners"""
    title, artist = facts["title"], facts["artist_name"]
    plain = " ".join(re.sub(r"[\(\[].*?[\)\]]", " ", title).split()) or title
    held: Dict[str, list] = {}

    def asked(key: tuple, fetch: Callable[[], Any]) -> list:
        # nothing found is not kept: some clients answer that when they are down
        try:
            return _cached((*key, source), lambda: fetch() or None) or []
        except Exception as exc:  # noqa: BLE001 - the other way of finding it may answer
            logger.debug("%s didn't answer for %s: %s", source, key, exc)
            return []

    def named(item: Any) -> bool:
        return same_title(title, _attr(item, "name", "title", default=""))

    for code in facts["song_codes"]:
        items = asked(("song", code), lambda code=code: song_releases(source, code))
        for release_id, item in {str(_attr(i, "id", "album_id")): i for i in items}.items():
            held.setdefault(release_id, [item, 0])[1] += 1
        if source == "musicbrainz" and any(named(item) for item in items):
            break  # up to three calls a song, at one a second

    rows = {key: (item, songs) for key, (item, songs) in sorted(
        held.items(), key=lambda hit: (not named(hit[1][0]), -hit[1][1])) if songs > 1 or named(item)}
    people = [name for item, _songs in rows.values() for name in _artist_names(item)]
    others = [item for item in asked(("title", plain.casefold()), lambda: search(source, "", plain))
              if named(item) and (not people or any(_same_artist(item, name) for name in people))]
    for item in others[:OTHERS_LISTED]:
        rows.setdefault(str(_attr(item, "id", "album_id")), (item, 0))
    listed = [version_row(source, item, facts["release_ids"], artist_name=artist, songs=songs)
              for item, songs in rows.values()]
    return sorted([row for row in listed if row], key=lambda row: not row["current"])


def _list_elsewhere(group: Dict[str, Any], facts: Dict[str, Any], *providers: Any) -> None:
    group["versions"] = _elsewhere(group["source"], facts, *providers)
    if group["versions"] and all(row["by"] for row in group["versions"]):
        group["hint"] = (f"Nothing of this title by {facts['artist_name']}. "
                         "These have your songs on them or the same title.")


def list_versions(
    database: Any,
    album_id: int,
    *,
    source: Optional[str] = None,
    editions: Callable[[str, str], Optional[list]] = None,
    group_of: Callable[[str], Optional[str]] = None,
    artist_albums: Callable[[str, str, str], Optional[list]] = None,
    song_releases: Callable[[str, str], Optional[list]] = None,
    search: Callable[[str, str, str], Optional[list]] = None,
) -> Optional[Dict[str, Any]]:
    """the album's other versions, grouped by source. None when the album is gone."""
    editions = editions or fetch_release_group_editions
    group_of = group_of or fetch_release_group_id
    artist_albums = artist_albums or fetch_artist_albums
    elsewhere = (song_releases or fetch_song_releases, search or search_source_albums)
    with closing(database._get_connection()) as conn:
        facts = album_facts(conn, album_id)
    if facts is None:
        return None
    current = facts["release_ids"]
    groups: List[Dict[str, Any]] = []

    # musicbrainz release group: the editions picard lists
    rg = facts["release_group_id"]
    if not rg and current.get("musicbrainz"):
        rg = _cached(("mb-rg-of", current["musicbrainz"]), lambda: group_of(current["musicbrainz"]))
    mb = {"source": "musicbrainz", "label": "MusicBrainz", "versions": []}
    if rg:
        try:
            found = _cached(("mb-editions", rg), lambda: editions(rg, facts["artist_name"]))
        except Exception as exc:  # noqa: BLE001 - one source failing is not the picker failing
            logger.debug("release group %s editions failed: %s", rg, exc)
            found, mb["error"] = None, "MusicBrainz didn't answer, try again in a bit"
        rows = [version_row("musicbrainz", item, current) for item in (found or [])]
        mb["versions"] = _sort([r for r in rows if r])
    else:
        _list_elsewhere(mb, facts, *elsewhere)
        if not mb["versions"]:
            mb["note"] = "No MusicBrainz release group is known for this album yet"
    groups.append(mb)

    # the primary source: same title by the same artist
    primary = str(source or primary_source() or "").lower()
    if primary and primary != "musicbrainz":
        group = {"source": primary, "label": _source_label(primary), "versions": []}
        artist_id = facts["artist_ids"].get(primary, "")
        try:
            found = _cached(("artist-albums", primary, artist_id or facts["artist_name"].casefold()),
                            lambda: artist_albums(primary, artist_id, facts["artist_name"]))
        except Exception as exc:  # noqa: BLE001
            logger.debug("%s artist albums failed: %s", primary, exc)
            found, group["error"] = None, f"{group['label']} didn't answer, try again in a bit"
        rows = [version_row(primary, item, current) for item in (found or [])
                if same_title(facts["title"], _attr(item, "name", "title", default=""))]
        group["versions"] = _sort([r for r in rows if r])
        if not group["versions"] and "error" not in group:
            _list_elsewhere(group, facts, *elsewhere)
        groups.insert(0, group)

    return {"album": {k: facts[k] for k in ("id", "title", "artist_name", "track_count",
                                            "release_ids", "pinned")},
            "groups": groups}


def search_versions(
    database: Any,
    album_id: int,
    query: str,
    *,
    source: Optional[str] = None,
    search: Callable[[str, str, str], Optional[list]] = None,
    lookup_link: Callable[[str], Optional[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """a typed search for a version the lists don't have: this artist's
    releases first, then everybody else's with whose they are (#2978). a
    pasted release link or mbid is looked up by id instead (#2203)."""
    search = search or search_source_albums
    with closing(database._get_connection()) as conn:
        facts = album_facts(conn, album_id)
    if facts is None:
        return None
    text = str(query or "").strip() or facts["title"]
    artist = facts["artist_name"]
    current = facts["release_ids"]
    if lookup_link is None:
        from core.imports.album_link import lookup_album_link as lookup_link
    linked = lookup_link(text)
    if linked is not None:
        name = linked["source"]
        group = {"source": name, "label": "MusicBrainz" if name == "musicbrainz" else _source_label(name),
                 "versions": [r for r in (version_row(name, item, current, artist_name=artist)
                                          for item in linked["albums"]) if r]}
        if linked["message"]:
            group["note"] = linked["message"]
        return {"groups": [group]}
    primary = str(source or primary_source() or "").lower()
    sources = [s for s in dict.fromkeys([primary, "musicbrainz"]) if s]
    groups = []
    for name in sources:
        group = {"source": name, "label": "MusicBrainz" if name == "musicbrainz" else _source_label(name),
                 "versions": []}
        found: Dict[str, Dict[str, Any]] = {}
        for who in dict.fromkeys((artist, "")):
            try:
                items = search(name, who, text) or []
            except Exception as exc:  # noqa: BLE001
                logger.debug("%s version search failed: %s", name, exc)
                group["error"] = f"{group['label']} search failed"
                continue
            for row in (version_row(name, item, current, artist_name=artist) for item in items):
                if row:
                    found.setdefault(row["id"], row)
        if found:
            group.pop("error", None)
        group["versions"] = sorted(found.values(), key=lambda row: bool(row["by"]))
        groups.append(group)
    return {"groups": groups}


def _release_facts(source: str, release_id: str,
                   fetch: Optional[Callable[[str, str], Optional[Dict[str, Any]]]] = None) -> Dict[str, Any]:
    """what the source says of one release, {} when it doesn't answer"""
    try:
        return _cached(("facts", source, release_id),
                       lambda: (fetch or fetch_release_facts)(source, release_id) or None) or {}
    except Exception as exc:  # noqa: BLE001 - the switch stands without them
        logger.debug("no facts for %s release %s: %s", source, release_id, exc)
        return {}


def _joins_another(candidates: Iterable[Dict[str, Any]]) -> bool:
    """the release is here already under its own artist"""
    return any(candidate["artist"] for candidate in candidates)


def preview_version(
    database: Any,
    album_id: int,
    source: str,
    release_id: str,
    *,
    title: Optional[str] = None,
    tracklist: Callable[[str, str], List[Dict[str, Any]]] = None,
    release_facts: Callable[[str, str], Optional[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """what switching would change: the track count, how the files on disk line
    up against the new tracklist, whether another album holds the release,
    which albums it would merge with (#2178), and the artist the album goes to
    when the release isn't its artist's (``moves_to``, ``by`` names them all;
    #2978). ``title`` is the version's title, from the list the picker showed.

    the version the album already points at previews too: applying it puts
    the edition's title, type and date on the row, and merges a split."""
    from core.imports.reassign_album import build_reassign_plan
    from core.imports.reassign_service import local_album_tracks, target_tracks
    from core.library2.match_status import provider_id_owner
    from core.library2.release_artist_repair import owner_of_pick
    from core.metadata.canonical_version import CANONICAL_ALBUM_SOURCES

    source = str(source or "").strip().lower()
    release_id = str(release_id or "").strip()
    if source not in CANONICAL_ALBUM_SOURCES:
        return {"success": False, "error": f"Versions from {source or 'that source'} can't be pinned"}
    if not release_id:
        return {"success": False, "error": "Pick a version first"}
    tracklist = tracklist or target_tracks
    artists = _release_facts(source, release_id, release_facts).get("artists") or []
    with closing(database._get_connection()) as conn:
        facts = album_facts(conn, album_id)
        if facts is None:
            return {"success": False, "error": "That album is gone"}
        owner = provider_id_owner(conn, "album", source, release_id)
        held_by = None
        if owner is not None and int(owner) != int(album_id):
            other = conn.execute("SELECT title FROM lib2_albums WHERE id=?", (int(owner),)).fetchone()
            held_by = {"id": int(owner), "title": other[0] if other else ""}
        merge_with = merge_candidates(conn, album_id, source, release_id, title=title, artists=artists)
        goes_to = None if _joins_another(merge_with) else owner_of_pick(conn, album_id, source, artists)
    already_current = facts["release_ids"].get(source) == release_id
    targets = tracklist(source, release_id) or []
    if not targets:
        return {"success": False, "error": "Couldn't read that version's tracklist"}
    locals_ = local_album_tracks(database, f"lib2:{int(album_id)}")
    plan = build_reassign_plan(locals_, targets) if locals_ else None
    pairings = [{
        "local_title": p.local_title,
        "local_track_number": p.local_track_number,
        "target_title": p.target_title,
        "target_track_number": p.target_track_number,
        "matched_by": p.matched_by,
        "mapped": p.mapped,
    } for p in (plan.pairings if plan else [])]
    return {
        "success": True,
        "source": source,
        "release_id": release_id,
        "track_count_before": facts["track_count"],
        "track_count_after": len(targets),
        "owned_count": len(locals_),
        "mapped_count": len(plan.mapped) if plan else 0,
        "unmapped_count": len(plan.unmapped) if plan else 0,
        "pairings": pairings,
        "tracks": [{"title": t.get("name"), "track_number": t.get("track_number"),
                    "disc_number": t.get("disc_number")} for t in targets],
        "held_by": held_by,
        "already_current": already_current,
        "merge_with": merge_with,
        "by": ", ".join(_artist_names({"artists": artists})) if goes_to else None,
        "moves_to": goes_to["name"] if goes_to else None,
    }


def _owned_files(conn: Any, album_id: int) -> int:
    row = conn.execute(
        "SELECT COUNT(DISTINCT t.id) FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id = t.id"
        " WHERE t.album_id = ? AND COALESCE(f.file_state, 'active') = 'active'",
        (int(album_id),)).fetchone()
    return int(row[0] or 0) if row else 0


def _credited_rows(conn: Any, source: str, artists: Iterable[Any]) -> List[int]:
    """the library's artists a release is credited to, their other names with them"""
    from core.library2.artist_aliases import resolve_alias_group
    from core.library2.autolink import _find_or_create_artist
    rows: List[int] = []
    for artist in artists or ():
        known = artist if isinstance(artist, dict) else {"name": artist}
        name = str(known.get("name") or "").strip()
        found = _find_or_create_artist(conn, name, create=False, spotify_id=known.get("id") or None,
                                       source=source) if name else None
        if found is not None:
            rows.extend(resolve_alias_group(conn, int(found)) or [int(found)])
    return rows


def merge_candidates(conn: Any, album_id: int, source: str, release_id: str, *,
                     title: Optional[str] = None, artists: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    """albums that are the picked edition too (#2178), of this album's artist
    and of the ``artists`` the edition is credited to (#2978: one release
    filed once per name in its credit).

    - the album that already holds the release id, when it is by the same
      artist. switching used to move the id over, so the files stayed split
      over two rows and the other album lost its match.
    - an album of the same title that holds no release of this source. it has
      nothing that says it is another edition. one holding a different
      release ("Views" next to "Views (Deluxe)") is left alone: two editions
      kept apart on purpose look exactly like that.

    - the album that holds the release id under somebody it is not credited
      to, when that id is no guess (``release_credit.album_of_release``): an id
      a search by title left on a stranger's album says nothing.

    ``holds`` says which one already is the edition: that one stays and the
    other folds into it. so does one of another artist, ``artist`` names them:
    this album is the one filed wrong. ``locked`` (#2046): a reviewed album
    isn't merged away from another album's page.
    """
    from core.library2 import locks
    from core.library2.editions import album_release_ids
    from core.library2.match_status import provider_id_owner
    from core.library2.provider_ids import provider_only
    from core.library2.release_credit import album_of_release

    here = conn.execute("SELECT id, primary_artist_id, title FROM lib2_albums WHERE id=?",
                        (int(album_id),)).fetchone()
    if here is None or here["primary_artist_id"] is None:
        return []
    titles = [t for t in (title, here["title"]) if str(t or "").strip()]
    owner = provider_id_owner(conn, "album", source, release_id)
    mine = int(here["primary_artist_id"])
    whose = {mine, *_credited_rows(conn, source, artists)}
    known = next((found for t in titles if (found := album_of_release(conn, source, release_id, t))), None)
    marks = ",".join("?" for _ in whose)
    out: List[Dict[str, Any]] = []
    for row in conn.execute(
            "SELECT al.*, ar.name AS artist_name FROM lib2_albums al"
            " JOIN lib2_artists ar ON ar.id = al.primary_artist_id"
            f" WHERE (al.primary_artist_id IN ({marks}) OR al.id=?) AND al.id<>? ORDER BY al.id",
            (*whose, known, int(album_id))).fetchall():
        holds = owner is not None and int(owner) == int(row["id"])
        theirs = int(row["primary_artist_id"]) != mine
        if not holds or theirs:
            if not any(same_title(row["title"], t) for t in titles):
                continue
        if not holds and provider_only(album_release_ids(row)).get(source):
            continue
        out.append({
            "id": int(row["id"]),
            "title": row["title"] or "",
            "artist": (row["artist_name"] or "") if theirs else None,
            "holds": holds,
            "owned_count": _owned_files(conn, int(row["id"])),
            "track_count": int(row["track_count"] or 0) or None,
            "locked": locks.is_locked("album", int(row["id"]), conn=conn),
        })
    # the holder first: it is the one the picked edition already is
    out.sort(key=lambda c: (not c["holds"], c["id"]))
    return out


def _twin_track(track: Dict[str, Any], kept: List[Dict[str, Any]], album_title: Any,
                artist_name: Any, two_songs: Callable[[Any, Any], Optional[bool]]) -> Optional[Dict[str, Any]]:
    """the kept album's row for the same song: the one that is the same entry
    of the release, else the same position and the same song (the leftover
    fold's test), else the one row with its title. never the row of another
    song that shares the title (``guest_versions.two_songs``)."""
    from core.library2.dedup_repair import _same_song
    from core.library2.recording_links import normalize_title
    key = normalize_title(track["title"] or "")
    named = [row for row in kept if key and normalize_title(row["title"] or "") == key]
    said = {row["id"]: two_songs(track["id"], row["id"]) for row in named}
    for row in named:
        if said[row["id"]] is False:
            return row
    kept = [row for row in kept if not said.get(row["id"])]
    for row in kept:
        if (track["track_number"] is not None and row["track_number"] == track["track_number"]
                and row["disc"] == track["disc"]
                and _same_song(track, row, album_title, artist_name)):
            return row
    named = [row for row in named if not said[row["id"]]]
    return named[0] if len(named) == 1 else None


def _recount(conn: Any, *artist_ids: Any) -> None:
    """the artists' album and track counts are counted again"""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                    " AND name='lib2_artist_rollup'").fetchone():
        conn.executemany("UPDATE lib2_artist_rollup SET computed_at=0 WHERE artist_id=?",
                         [(artist,) for artist in dict.fromkeys(artist_ids)])


def merge_album_into(conn: Any, keep_id: int, other_id: int) -> Dict[str, int]:
    """fold ``other_id`` into ``keep_id``: one album of the artist split over
    two rows (#2178). does not commit, touches no files.

    built from the folds the library already runs. a song both rows have
    becomes one track holding both files (the catalogue merge's file move and
    the twin fold's carry of plays, rules, wishlist links, edits and a
    redirect); the rest of the tracks move over as they are. the other row's
    editions, rules, mappings, findings and edits move to the kept one, then
    the row goes. the files stay where they are: Rename / Organize files them
    under the kept album, and a second copy of one song shows as that track's
    second file for the duplicate tools.
    """
    from core.library2.catalogue_duplicates import _move_references
    from core.library2.catalogue_identity import record_redirect
    from core.library2.dedup_repair import (
        _carry_folded_track, _delete_placeholder_track, _move_overrides)
    from core.library2.editions import album_release_ids, sync_default_edition
    from core.library2.entity_history import record_entity_merge
    from core.library2.guest_versions import album_songs, two_songs
    from core.library2.provider_ids import provider_only
    from core.library2.title_heals import _tracklists
    from core.library2.track_files import elect_primary_file
    from core.library2.wanted import recompute_wanted_for_entity

    keep_id, other_id = int(keep_id), int(other_id)
    if keep_id == other_id:
        raise ValueError("An album can't be merged into itself")
    cursor = conn.cursor()
    keep = conn.execute(
        "SELECT al.*, ar.name AS artist_name FROM lib2_albums al"
        " LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE al.id=?",
        (keep_id,)).fetchone()
    other = conn.execute("SELECT * FROM lib2_albums WHERE id=?", (other_id,)).fetchone()
    if keep is None or other is None:
        raise LookupError("One of the two albums is gone")
    track_sql = ("SELECT id, title, track_number, COALESCE(disc_number, 1) AS disc, duration,"
                 " album_id FROM lib2_tracks WHERE album_id=? ORDER BY id")
    kept = [dict(r) for r in conn.execute(track_sql, (keep_id,))]
    profiles = {1} | {int(r[0]) for r in conn.execute(
        "SELECT profile_id FROM lib2_monitor_rules WHERE entity_type='album' AND entity_id IN (?,?)",
        (keep_id, other_id)) if r[0] is not None}
    stats = {"tracks_moved": 0, "tracks_folded": 0}
    songs = {**album_songs(conn, keep_id), **album_songs(conn, other_id)}
    lists = _tracklists(conn, keep_id)
    for track in [dict(r) for r in conn.execute(track_sql, (other_id,))]:
        twin = _twin_track(track, kept, keep["title"], keep["artist_name"],
                           lambda one, two: two_songs(songs[one], songs[two], lists))
        if twin is None:
            cursor.execute("UPDATE lib2_tracks SET album_id=?, updated_at=CURRENT_TIMESTAMP"
                           " WHERE id=?", (keep_id, track["id"]))
            stats["tracks_moved"] += 1
            continue
        # the same song on both: one track, both files (the kept row's own
        # primary stays primary until the election says otherwise)
        cursor.execute("UPDATE lib2_track_files SET track_id=?, is_primary=0 WHERE track_id=?",
                       (twin["id"], track["id"]))
        _carry_folded_track(conn, int(track["id"]), int(twin["id"]))
        cursor.execute("UPDATE OR IGNORE lib2_track_artists SET track_id=? WHERE track_id=?",
                       (twin["id"], track["id"]))
        cursor.execute("DELETE FROM lib2_track_artists WHERE track_id=?", (track["id"],))
        _delete_placeholder_track(cursor, int(track["id"]))
        elect_primary_file(conn, int(twin["id"]))
        stats["tracks_folded"] += 1

    _move_references(conn, "album", other_id, keep_id)
    _move_overrides(conn, "release_group", other_id, keep_id)
    # the other row's releases stay on record as editions of the kept album,
    # never a second default (the catalogue merge does the same). its own
    # release gets its edition first: a row nothing read an edition for yet
    # has none, and its ids would go with it
    sync_default_edition(cursor, other_id)
    cursor.execute("UPDATE lib2_release_editions SET release_group_id=?, is_default=0"
                   " WHERE release_group_id=?", (keep_id, other_id))
    cursor.execute("""INSERT OR IGNORE INTO lib2_album_artists(album_id, artist_id, role)
        SELECT ?, artist_id, role FROM lib2_album_artists
         WHERE album_id=? AND role<>'primary'""", (keep_id, other_id))
    record_redirect(conn, "album", other_id, keep_id, provider_only(album_release_ids(other)),
                    {"merged": "other_versions"},
                    target_provider_ids=provider_only(album_release_ids(keep)))
    record_entity_merge(conn, source_type="release_group", source_id=other_id,
                        target_type="release_group", target_id=keep_id,
                        change_source="other_versions_merge")
    cursor.execute("DELETE FROM lib2_monitor_rules WHERE entity_type='album' AND entity_id=?",
                   (other_id,))
    cursor.execute("DELETE FROM lib2_album_artists WHERE album_id=?", (other_id,))
    cursor.execute("DELETE FROM lib2_albums WHERE id=?", (other_id,))
    # a track that moved over kept the other row's number: one that lands on
    # another song's goes to the number its own file gives it (wolf39us)
    from core.library2.track_numbers import heal_colliding_numbers
    stats["tracks_renumbered"] = heal_colliding_numbers(conn, [keep_id])
    cursor.execute("UPDATE lib2_albums SET track_count=(SELECT COUNT(*) FROM lib2_tracks"
                   " WHERE album_id=?), updated_at=CURRENT_TIMESTAMP WHERE id=?",
                   (keep_id, keep_id))
    for profile in sorted(profiles):
        recompute_wanted_for_entity(conn, "album", keep_id, profile_id=profile)
    _recount(conn, keep["primary_artist_id"], other["primary_artist_id"])
    logger.info("Album %s merged into %s from Other versions: %s", other_id, keep_id, stats)
    return stats


_TYPE_WORDS = {"album": "album", "ep": "ep", "single": "single", "compilation": "compilation"}


def _version_type(source: str, raw: Any, track_count: Optional[int]) -> Optional[str]:
    """the edition's release type by the same rule the download filing uses:
    spotify calls EPs singles, so its 'single' splits by track count."""
    if not str(raw or "").strip() and not track_count:
        return None
    from core.imports.paths import get_album_type_display
    return _TYPE_WORDS.get(get_album_type_display(raw, track_count, source).strip().lower())


def _int(value: Any) -> Optional[int]:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def stamp_version(conn: Any, album_id: int, source: str, version: Dict[str, Any]) -> List[str]:
    """put the picked edition's title, type, date and track count on the album
    row (#2178). does not commit; answers the columns it wrote.

    the row kept the old release's title and type, so the picker marked the
    new edition current on a row that still read "(Hot S**t) Country Grammar",
    in the EP section. a hand edit (an override) still wins on the page, and
    a type the person set by hand is not touched at all. a compilation, live
    or other kind isn't turned into an album by a source that only says
    album/single by track count.
    """
    row = conn.execute("SELECT album_type, filed_release FROM lib2_albums WHERE id=?",
                       (int(album_id),)).fetchone()
    if row is None:
        return []
    overridden = set()
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                    " AND name='lib2_metadata_overrides'").fetchone():
        overridden = {r[0] for r in conn.execute(
            "SELECT field_name FROM lib2_metadata_overrides"
            " WHERE entity_type='release_group' AND entity_id=?", (int(album_id),))}
    sets: Dict[str, Any] = {}
    title = str(version.get("title") or "").strip()
    if title:
        sets["title"] = title
    date = str(version.get("date") or "").strip()
    if date:
        sets["release_date"] = date
        if date[:4].isdigit():
            sets["year"] = int(date[:4])
    count = _int(version.get("track_count"))
    if count:
        sets["expected_track_count"] = count
    kind = _version_type(source, version.get("album_type"), count)
    current = str(row["album_type"] or "").strip().lower()
    if (kind and "album_type" not in overridden
            and (current in ("", "album", "ep", "single") or kind == "compilation")):
        sets["album_type"] = kind
        sets["album_type_known"] = 1
        # a reorganize files the release the way its last download did: that
        # was the old edition, so it would file it back under EP/
        try:
            filed = json.loads(row["filed_release"] or "{}")
        except (TypeError, ValueError):
            filed = {}
        if isinstance(filed, dict) and filed.get("type"):
            filed.update({"type": kind, "total_tracks": count or 0, "source": source,
                          "locked": False})
            sets["filed_release"] = json.dumps(filed)
    if not sets:
        return []
    conn.execute(
        f"UPDATE lib2_albums SET {', '.join(f'{k}=?' for k in sets)},"
        " updated_at=CURRENT_TIMESTAMP WHERE id=?", (*sets.values(), int(album_id)))
    return list(sets)


def fetch_release_facts(source: str, release_id: str) -> Optional[Dict[str, Any]]:
    """title, date, type, track count and credited artists of one release,
    from its source."""
    from core.metadata.album_tracks import _build_album_info, get_album_for_source
    raw = get_album_for_source(source, release_id)
    if not raw:
        return None
    info = _build_album_info(raw, release_id, source=source)
    return {"title": info.get("name"), "date": info.get("release_date"),
            "album_type": info.get("album_type"), "track_count": info.get("total_tracks"),
            "artists": info.get("artists") or []}


def _file_under_its_artist(conn: Any, album_id: int, source: str, artists: Iterable[Any]) -> tuple:
    """after a pick: the album goes to the release's artist when it is filed
    under somebody else (#2978), and its files wait for the findings-only
    Re-tag and Reorganize run, as after the repair's own moves. answers
    ``(album, their name)``, the name None when it stayed. another album than
    before: that artist had the release already. does not commit"""
    from core.library2.catalogue_identity import resolve_native_id
    from core.library2.release_artist_repair import file_under, owner_of_pick
    from core.library2.various_artists_guard import queue_findings_followup
    owner = owner_of_pick(conn, album_id, source, artists)
    if owner is None:
        return album_id, None

    def filed(album: int) -> tuple:
        return tuple(conn.execute(
            "SELECT ar.id, ar.name FROM lib2_albums al JOIN lib2_artists ar"
            " ON ar.id=al.primary_artist_id WHERE al.id=?", (album,)).fetchone() or (None, None))

    before, _name = filed(album_id)
    track_ids = file_under(conn, [album_id], owner)
    album_id = resolve_native_id(conn, "album", album_id)
    after, name = filed(album_id)
    if after in (None, before):
        raise ValueError(f"The album couldn't be filed under {owner['name']}")
    queue_findings_followup(conn, track_ids, reason="release_back_under_album_artist")
    _recount(conn, before, after)
    return album_id, name


def apply_version(database: Any, album_id: int, source: str, release_id: str, *,
                  actor: str, version: Optional[Dict[str, Any]] = None,
                  merge_album_id: Any = None,
                  release_facts: Callable[[str, str], Optional[Dict[str, Any]]] = None,
                  ) -> Dict[str, Any]:
    """point the album at the picked version: the manual album match (#758),
    which sets the release id and pins it, and the edition's title, type and
    date on the row (#2178).

    ``version`` is the row the picker showed (title, date, album_type,
    track_count); without one the source is asked. ``merge_album_id`` is one
    of :func:`merge_candidates`: the album that already is the edition keeps
    it and the other folds in. answers ``album_id``, the album left standing,
    and ``filed_under``: the artist it moved to, None when it stayed (#2978).
    """
    from core.library2.artist_aliases import resolve_alias_group
    from core.library2.match_status import apply_manual_match
    from core.library2.release_artist_repair import performer_stays
    from core.metadata.canonical_version import CANONICAL_ALBUM_SOURCES

    source = str(source or "").strip().lower()
    release_id = str(release_id or "").strip()
    if source not in CANONICAL_ALBUM_SOURCES or not release_id:
        return {"success": False, "error": "Pick a version from the list"}
    said = _release_facts(source, release_id, release_facts)
    artists = said.get("artists") or []
    facts = {k: (version or {}).get(k) for k in ("title", "date", "album_type", "track_count")}
    if not any(facts.values()):
        facts = said
    keep, merged = int(album_id), None
    conn = database._get_connection()
    try:
        if conn.execute("SELECT 1 FROM lib2_albums WHERE id=?", (keep,)).fetchone() is None:
            return {"success": False, "error": "That album is gone"}
        candidates = merge_candidates(conn, keep, source, release_id, title=facts.get("title"), artists=artists)
        if merge_album_id not in (None, ""):
            pick = next((c for c in candidates if str(c["id"]) == str(merge_album_id)), None)
            if pick is None:
                return {"success": False, "error": "That album isn't this version, so it can't be merged here"}
            if pick["locked"]:
                return {"success": False,
                        "error": f"{pick['title'] or 'That album'} is locked. Unlock it to merge"}
            keep, merged = (pick["id"], keep) if pick["holds"] or pick["artist"] else (keep, pick["id"])
            if pick["artist"]:
                # this album was somebody else's: they keep their songs on it
                filed = conn.execute(
                    "SELECT ar.id, ar.name FROM lib2_albums al JOIN lib2_artists ar"
                    " ON ar.id=al.primary_artist_id WHERE al.id=?", (merged,)).fetchone()
                performer_stays(conn, merged, resolve_alias_group(conn, int(filed["id"])) or [int(filed["id"])],
                                filed["name"] or "")
        apply_manual_match(conn, "album", keep, source, release_id, actor=actor)
        stats = merge_album_into(conn, keep, merged) if merged is not None else {}
        stamped = stamp_version(conn, keep, source, facts)
        # a switch past an album of the release's own artist leaves both where
        # they are: moving would make them one, and that was not picked
        filed_under = None
        if merged is not None or not _joins_another(candidates):
            keep, filed_under = _file_under_its_artist(conn, keep, source, artists)
        conn.commit()
    except (LookupError, ValueError) as exc:
        conn.rollback()
        return {"success": False, "error": str(exc)}
    finally:
        conn.close()
    return {"success": True, "source": source, "release_id": release_id, "album_id": keep,
            "merged_album_id": merged, "filed_under": filed_under, "stamped": stamped, **stats}


__all__ = [
    "list_versions", "search_versions", "preview_version", "apply_version",
    "merge_candidates", "merge_album_into", "stamp_version",
    "version_row", "same_title", "album_facts", "clear_cache",
]
