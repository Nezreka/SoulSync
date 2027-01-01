"""Auto-link freshly imported downloads into the Library v2 tables.

Called from the post-processing side effects (``core/imports/side_effects.py``)
once a download has its final processed path. Best-effort and strictly additive:
it never raises into the pipeline and follows the native catalogue cutover.

This closes the wanted-loop: monitor a discography release → tracks mirror into
the wishlist → the download pipeline fetches a file → the file appears in
Library v2 immediately (no full re-import needed).

Matching prefers existing rows (including fileless rows materialized from a
provider tracklist — attaching a file to one flips it from "missing" to
"present") and only creates artist/album/track rows when genuinely new.
"""

from __future__ import annotations

import json
import os
import re
from contextlib import closing
from typing import Any, Dict, Optional

from utils.logging_config import get_logger

from .importer import (
    dedup_title_key,
    looks_like_foreign_provider_id,
    normalize_name,
    release_title_key,
)
from .path_drift import split_track_numbering
from .release_split import is_other_release_by_year, tag_year
from .tag_cache import read_tag_snapshot

logger = get_logger("library2.autolink")

# Sentinel used by the same-named legacy/provider fallbacks across the app;
# reusing the string keeps a later real match able to fold these rows away.
UNKNOWN_ARTIST = "Unknown Artist"

_PROVIDER_ID_PLACEHOLDERS = {
    "auto_import", "explicit_album", "explicit_artist", "from_sync_modal",
    "library_v2", "staging", "wishlist", "wishlist_album",
}
_PROVIDER_ID_PLACEHOLDER_PREFIXES = ("lib2-album:", "lib2-artist:", "lib2-track:")


def _clean_provider_id(value: Any) -> Optional[str]:
    """Return a real provider id, never an internal compatibility token."""
    text = str(value or "").strip()
    lowered = text.casefold()
    if (not text or lowered in _PROVIDER_ID_PLACEHOLDERS
            or lowered.startswith(_PROVIDER_ID_PLACEHOLDER_PREFIXES)):
        return None
    return text


def _download_id_names(context: Any, provider_id: Optional[str], *,
                       source: Optional[str] = None) -> list:
    """every name the download pairs ``provider_id`` with (#2762)"""
    from core.library2.artist_id_names import download_id_names
    return download_id_names(context, _clean_provider_id(provider_id), source=source)


def _metadata_source(*values: Any) -> Optional[str]:
    for value in values:
        source = str(value or "").strip().lower()
        if source and source not in _PROVIDER_ID_PLACEHOLDERS:
            return source
    return None


def _get(ti: Dict[str, Any], *keys: str) -> str:
    for key in keys:
        val = ti.get(key)
        if isinstance(val, dict):
            val = val.get("name")
        if val:
            return str(val)
    return ""


def _primary_artist_name(ti: Dict[str, Any]) -> str:
    artists = ti.get("artists")
    if isinstance(artists, list) and artists:
        first = artists[0]
        if isinstance(first, dict) and first.get("name"):
            return str(first["name"])
        if isinstance(first, str) and first:
            return first
    return _get(ti, "artist")


def _release_artist_name(file_path: str, album: Dict[str, Any], lead: str) -> Optional[str]:
    """whose release a downloaded track is on, when that isn't its lead.

    the file's album artist tag, which the import just wrote with the same
    choice its folder took, else the album's first credited artist. track 8
    of 16BL's dj mix is by Rampa and a PhaseOne single fetched for 12th
    Planet is tagged 12th Planet: filing each under its track's lead split
    one release over every performer and put each of them on the Artists
    list (#2142). "A & B" with the lead listed first stays the lead's, the
    way the folder files a collab. None: the lead's own.
    """
    listed = []
    for entry in (album.get("artists") or []) if isinstance(album, dict) else []:
        name = entry.get("name") if isinstance(entry, dict) else entry
        if isinstance(name, str) and name.strip():
            listed.append(name.strip())
    tagged = None
    if file_path:
        try:
            from core.imports.track_number import read_embedded_album_artist
            tagged = read_embedded_album_artist(file_path)
        except Exception as exc:  # noqa: BLE001 - the album context still says
            logger.debug("album artist tag read failed (%s): %s", file_path, exc)
    candidate = str(tagged or (listed[0] if listed else "") or "").strip()
    if normalize_name(candidate) in ("", normalize_name(UNKNOWN_ARTIST)):
        return None
    from core.imports.collab_artist import listed_primary_of
    # #2240: a credit line given as one name ("12th Planet, BARELY ALIVE &
    # PhaseOne": itunes' artist, or an 'all artists combined' tag) is its
    # first artist's release, never an artist of its own. the lead can be
    # that same whole line, so a match on it no longer keeps it whole
    candidate = credit_release_artist(candidate, (lead, *listed)) or candidate
    for name in (lead, *listed):
        if name and (normalize_name(name) == normalize_name(candidate)
                     or listed_primary_of(candidate, name)):
            return None if normalize_name(name) == normalize_name(lead or "") else name
    return candidate


def _release_kind(context: Dict[str, Any], raw_type: Any, total_tracks: Any,
                  duration_ms: Any):
    """``(kind, said)``: the release kind the library files the album under,
    and whether a source said it. the same kind its folder took ($albumtype):
    a bare 'album' is every source's default (itunes and deezer's track
    lookups say it of every single), so the release's shape decides it, as
    the path builder does. 'Bubzstep', one track, went to Albums while its
    folder said Single (#2240). ('', False) when nothing says anything."""
    raw = str(raw_type or "").strip().lower()
    raw = {"compile": "compilation", "compilations": "compilation"}.get(raw, raw)
    if raw and raw != "album":
        return raw, True
    filed = context.get("_filed_release") if isinstance(context, dict) else None
    kind = ""
    try:
        if isinstance(filed, dict) and filed.get("type"):
            from core.imports.paths import get_album_type_display
            kind = get_album_type_display(
                filed["type"], filed.get("total_tracks"), str(filed.get("source") or ""),
                bool(filed.get("locked")), filed.get("duration_ms") or None).strip().lower()
        elif raw and int(total_tracks or 0) > 0:
            from core.metadata.release_type import release_type_from_shape
            kind = release_type_from_shape(total_tracks, duration_ms)
    except (TypeError, ValueError):
        kind = ""
    if kind not in ("album", "single", "ep", "compilation"):
        return raw, bool(raw)
    return kind, kind == raw


def credit_release_artist(credit: Any, known_names=()) -> str:
    """the artist a release credited to ``credit`` files under when
    ``credit`` is a whole credit line: its first artist. '' when it is one
    artist's name. ``known_names``: other names the release credits, which
    prove a line is a list, as the library's own artists do."""
    from core.imports.collab_artist import credit_lead_artist
    from core.library2.artist_lookup import credit_knowledge
    return credit_lead_artist(str(credit or ""), [n for n in known_names if n], **credit_knowledge())


def _primary_artist_provider_id(ti: Dict[str, Any]) -> Optional[str]:
    # `artists[0]["id"]` is populated by every client with its provider-local
    # id. §62.4: the namespace decision (spotify column vs. external_ids vs.
    # match-only) lives in `_provider_namespace`, driven by ti["provider"] and
    # the id's shape — non-Spotify ids never reach the spotify_id column.
    artists = ti.get("artists")
    if isinstance(artists, list) and artists:
        first = artists[0]
        if isinstance(first, dict) and first.get("id"):
            return str(first["id"])
    return None


def _provider_namespace(provider_id: Optional[str],
                        source: Optional[str]) -> Optional[str]:
    """Which external-id namespace an incoming id belongs to.

    - a provider marker is authoritative for its own id;
    - an unmarked id is used for compatibility matching only (``None``),
      never guessed into a namespace;
    - even an explicitly Spotify-marked id must pass the shape guard (numeric
      = Deezer/iTunes, UUID = MusicBrainz — §62.4's poison).
    """
    provider_id = _clean_provider_id(provider_id)
    if not provider_id:
        return None
    src = str(source or "").strip().lower() or None
    if src and src != "spotify":
        return src
    if src != "spotify":
        return None
    if looks_like_foreign_provider_id(provider_id):
        return None
    return "spotify"


def _row_external_ids(raw: Any) -> Dict[str, str]:
    if isinstance(raw, dict):
        value = raw
    else:
        try:
            value = json.loads(raw or "{}")
        except (TypeError, ValueError):
            return {}
    if not isinstance(value, dict):
        return {}
    return {
        str(source).strip().lower(): str(pid).strip()
        for source, pid in value.items()
        if str(source).strip() and str(pid).strip()
    }


def _qualified_provider_id(source: Optional[str], *mappings: Any) -> Optional[str]:
    if not source:
        return None
    for raw in mappings:
        provider_id = _clean_provider_id(_row_external_ids(raw).get(source))
        if provider_id:
            return provider_id
    return None


def _adopt_external_id(conn, table: str, row_id: int, namespace: str,
                       provider_id: str) -> None:
    """setdefault-style: record the id under its namespace, never overwrite."""
    provider_id = _clean_provider_id(provider_id)
    if not provider_id:
        return
    row = conn.execute(
        f"SELECT external_ids FROM {table} WHERE id=?", (row_id,)).fetchone()
    if row is None:
        return
    ids = _row_external_ids(row["external_ids"])
    if ids.get(namespace):
        return
    ids[namespace] = provider_id
    conn.execute(
        f"UPDATE {table} SET external_ids=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (json.dumps(ids, sort_keys=True, separators=(",", ":")), row_id))


def _conflicting_provider_id(row, namespace: Optional[str],
                             provider_id: Optional[str]) -> bool:
    """True when ``row`` already holds a DIFFERENT id under ``namespace``."""
    if not namespace or not provider_id:
        return False
    if namespace == "spotify":
        held = _clean_provider_id(row["spotify_id"])
        # a numeric/uuid value in the spotify column is the old poison, not a
        # real spotify identity, so it cannot prove a different artist
        if held and looks_like_foreign_provider_id(held):
            return False
    else:
        held = _clean_provider_id(_row_external_ids(row["external_ids"]).get(namespace))
    return bool(held) and held != provider_id


def _user_cleared(conn, artist_id: int, service: Optional[str]) -> bool:
    """the user cleared this artist's match for ``service`` (Clear match):
    a download never puts an id there again on its own (#2786)"""
    if not service:
        return False
    try:
        from core.library2.match_status import _CLEARED_DETAIL
        row = conn.execute(
            "SELECT status, detail FROM lib2_provider_attempts "
            "WHERE entity_type='artist' AND entity_id=? AND service=?",
            (int(artist_id), str(service))).fetchone()
    except Exception:  # noqa: BLE001 - no ledger, nothing cleared
        return False
    return bool(row) and row[0] == "manual" and row[1] == _CLEARED_DETAIL


def _id_holder_fits(conn, name: str, artist_id: int) -> bool:
    """a group credit ("Mulan - Cast") found by its id is only ever the artist
    that is that credit: a person holding the id holds it by mistake (#2762)"""
    from core.library2.artist_id_names import holder_fits_credit, is_ensemble_credit
    if not is_ensemble_credit(name):
        return True
    row = conn.execute("SELECT name FROM lib2_artists WHERE id=?", (int(artist_id),)).fetchone()
    return row is None or holder_fits_credit(conn, name, row[0])


def _find_or_create_artist(conn, name: str, *, spotify_id: Optional[str] = None,
                           source: Optional[str] = None,
                           create: bool = True,
                           id_names: Any = ()) -> Optional[int]:
    """the artist a credit belongs to: the one it names, or the main artist of
    an alias that files its music there (#2948)"""
    from core.library2.alias_filing import filing_id
    return filing_id(conn, _named_artist(conn, name, spotify_id=spotify_id, source=source,
                                         create=create, id_names=id_names))


def _named_artist(conn, name: str, *, spotify_id: Optional[str] = None,
                  source: Optional[str] = None,
                  create: bool = True,
                  id_names: Any = ()) -> Optional[int]:
    """``create=False`` makes this a pure lookup: no id backfill, no INSERT,
    ``None`` when the artist has no catalogue row yet. ldp-02's discovery mode
    needs to ask "do we already have this artist?" on a plain GET without
    turning a read into a write.

    ``id_names``: every name the caller's download pairs ``spotify_id`` with.
    the id is used (to find, to store) only when it is ``name``'s (#2762)."""
    # ID match first: cheap (indexed) and — unlike name matching — survives
    # name-spelling variants of the same provider identity (e.g. a kanji vs.
    # romaji release credit), the case G8's alias-awareness gap calls out.
    provider_id = _clean_provider_id(spotify_id)
    namespace = _provider_namespace(provider_id, source)
    from core.various_artists_ids import is_various_artists_id
    if provider_id and is_various_artists_id(provider_id, namespace or source):
        # "Various Artists" is a credit, never this artist's id (#2229)
        provider_id = namespace = None
    if provider_id:
        # an id goes with its own name: one the download also pairs with
        # another credit, or a cast's id on a person, is nobody's here (#2762)
        from core.library2.artist_id_names import id_fits_name
        if not id_fits_name(conn, name, namespace or source, provider_id, id_names):
            provider_id = namespace = None
    if provider_id:
        if namespace == "spotify":
            row = conn.execute(
                "SELECT id FROM lib2_artists WHERE spotify_id = ? LIMIT 1",
                (provider_id,)).fetchone()
            if row and _id_holder_fits(conn, name, row["id"]):
                return row["id"]
        elif namespace is not None:
            # A real qualified id wins over the old poisoned-column fallback.
            # an indexed provider is a seek on its expression index; a LIKE
            # scanned every artist, once per credit, inside the catalogue
            # write transaction (review 5 R5-E-3)
            from core.library2.match_status import SERVICES
            from core.library2.provider_ids import external_id_sql

            if namespace in {service for service, _label, _ids in SERVICES}:
                lookup = (
                    "SELECT id, external_ids FROM lib2_artists WHERE "
                    f"{external_id_sql('external_ids', namespace)} = ?",
                    (provider_id,),
                )
            else:
                lookup = (
                    "SELECT id, external_ids FROM lib2_artists WHERE external_ids LIKE ?",
                    (f"%{provider_id}%",),
                )
            for candidate in conn.execute(*lookup):
                ids = _row_external_ids(candidate["external_ids"])
                if ids.get(namespace) == provider_id and \
                        _id_holder_fits(conn, name, candidate["id"]):
                    return candidate["id"]
            row = conn.execute(
                "SELECT id FROM lib2_artists WHERE spotify_id = ? LIMIT 1",
                (provider_id,),
            ).fetchone()
            if row and _id_holder_fits(conn, name, row["id"]):
                return row["id"]
        else:
            # Unknown namespaces may only hit the legacy poisoned column;
            # scanning every external_ids namespace can cross-link providers
            # that happen to use the same opaque id.
            row = conn.execute(
                "SELECT id FROM lib2_artists WHERE spotify_id = ? LIMIT 1",
                (provider_id,),
            ).fetchone()
            if row and _id_holder_fits(conn, name, row["id"]):
                return row["id"]

    key = normalize_name(name)
    if not key:
        return None
    # iss29-D13: an index seek on the stored normalized key. The previous
    # "fast path" was `WHERE lower(name) = ?`, which EXPLAIN reports as SCAN —
    # no index can cover the expression — and SQLite's `lower()` is ASCII-only,
    # so Cyrillic/Greek/Turkish names missed it and paid a second, Python-side
    # scan of the whole table on top. Measured at 100k artists: ~169 ms per
    # finished download, against ~0.004 ms here.
    row = None
    for candidate in conn.execute(
            "SELECT id, spotify_id, external_ids FROM lib2_artists WHERE name_key = ? "
            "ORDER BY id", (key,)):
        # a same-named row that already carries a different id for this
        # provider is a different artist, not a spelling of this one
        if _conflicting_provider_id(candidate, namespace, provider_id):
            continue
        row = candidate
        break
    if row is None:
        # Backstop for rows no keyed write path produced (direct SQL inserts,
        # ad-hoc repair). Scoped to exactly those, so the index answers it as a
        # seek over an empty set on a migrated library — and the startup
        # backfill hands any stragglers a key, keeping it that way.
        for candidate in conn.execute(
                "SELECT id, name, spotify_id, external_ids FROM lib2_artists "
                "WHERE name_key IS NULL"):
            if normalize_name(candidate["name"]) == key and not \
                    _conflicting_provider_id(candidate, namespace, provider_id):
                row = candidate
                break
    if row is not None:
        if not create:
            return row["id"]
        if namespace and _user_cleared(conn, row["id"], namespace):
            namespace = provider_id = None
        if namespace == "spotify":
            # Backfill so the next finished download for this artist can take
            # the indexed ID path above instead of falling through to here.
            conn.execute(
                "UPDATE lib2_artists SET spotify_id=?, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND spotify_id IS NULL", (provider_id, row["id"]))
        elif namespace is not None:
            _adopt_external_id(conn, "lib2_artists", row["id"], namespace, provider_id)
        if namespace in ("spotify", "deezer"):
            _materialize_credits(conn, row["id"])
        return row["id"]

    if not create:
        return None

    from core.library2.profile_lookup import default_quality_profile_id
    from core.library2.monitor_sync import artist_is_watchlisted
    external_json = (json.dumps({namespace: provider_id})
                     if namespace not in (None, "spotify") else "{}")
    provider_ids = {namespace: provider_id} if namespace and provider_id else {}
    monitored = int(artist_is_watchlisted(conn, name, provider_ids, profile_id=1))
    cur = conn.execute(
        "INSERT INTO lib2_artists(name, name_key, sort_name, spotify_id, external_ids, "
        "quality_profile_id, monitored) VALUES(?, ?, ?, ?, ?, ?, ?)",
        (name, key, name, provider_id if namespace == "spotify" else None,
         external_json, default_quality_profile_id(conn), monitored))
    if namespace in ("spotify", "deezer"):
        _materialize_credits(conn, cur.lastrowid)
    return cur.lastrowid


def _materialize_credits(conn, artist_id) -> None:
    """A guest credited on tracks matched before this artist joined (A04)."""
    from core.library2.provider_credits import materialize_artist_credits
    materialize_artist_credits(conn, artist_id)


def _row_release_mbid(row) -> str:
    """The MusicBrainz release id an album row holds (column, else external_ids)."""
    try:
        held = row["musicbrainz_id"]
    except (IndexError, KeyError):
        held = None
    return str(held or _row_external_ids(row["external_ids"]).get("musicbrainz") or "").strip()


def _find_or_create_album(conn, artist_id: int, title: str, *,
                          album_type: str, spotify_album_id: Optional[str] = None,
                          source: Optional[str] = None,
                          monitored: Optional[int] = None,
                          release_mbid: Optional[str] = None,
                          release_year: Any = None,
                          file_folder: Optional[str] = None,
                          album_type_said: bool = True,
                          song_id: Optional[str] = None) -> int:
    """``release_mbid``: the MusicBrainz release the file's own tags name
    (MUSICBRAINZ_ALBUMID). Two releases of one name (a standard and a "baby
    punk version") stay two albums, as 3.6.1's standalone scan kept them
    (#1299); a same-titled row with no release id yet takes this one.

    ``release_year`` / ``file_folder``: the tagged year and folder of a file
    known only by its tags. A same-titled row whose files all sit in other
    folders under another year is another release (#2110).

    ``song_id``: the source's id of the song the album is looked up for."""
    release_mbid = str(release_mbid or "").strip() or None
    release_year = tag_year(release_year)
    provider_id = _clean_provider_id(spotify_album_id)
    namespace = _provider_namespace(provider_id, source)
    from core.library2 import release_credit
    song_id = _clean_provider_id(song_id)
    if song_id and _provider_namespace(song_id, source) == namespace:
        holding = release_credit.album_with_song(conn, namespace, provider_id, song_id, artist_id)
        if holding is not None:
            return holding
    key = release_title_key(title)
    # dd28-09: ``_find_or_create_artist`` happily resolves an ALIAS row, but
    # the album lookup used to scope to that one artist id. A download booked
    # on the rōmaji spelling while the album sits under the kanji canonical
    # therefore created a SECOND lib2_albums row under the alias: the artist
    # page showed the album twice, the file landed on the duplicate, and the
    # original stayed fileless-but-monitored, so the wanted projection kept
    # proposing it for download forever. Searching the whole alias group is
    # exactly what the alias feature (§24/§40) exists for.
    from core.library2.artist_aliases import resolve_alias_group
    scope_ids = resolve_alias_group(conn, artist_id) or [artist_id]
    from core.library2.catalogue_identity import provider_alias
    merged = provider_alias(conn, "album", namespace, provider_id, artist_ids=set(scope_ids))
    if merged is not None:
        return merged
    placeholders = ",".join("?" for _ in scope_ids)
    rows = conn.execute(
        f"""SELECT DISTINCT al.id, al.title, al.spotify_id, al.external_ids,
                   al.musicbrainz_id
            FROM lib2_album_artists aa
            JOIN lib2_albums al ON al.id = aa.album_id
            WHERE aa.artist_id IN ({placeholders})""",
        tuple(scope_ids),
    ).fetchall()
    if provider_id:
        if namespace is not None and namespace != "spotify":
            for row in rows:
                if _row_external_ids(row["external_ids"]).get(namespace) == provider_id:
                    return row["id"]
        for row in rows:
            if row["spotify_id"] == provider_id:
                return row["id"]
        # the release is in the library under another artist: a soundtrack's
        # next song is sung by someone else, and made it a second album
        known = release_credit.album_of_release(conn, namespace, provider_id, title)
        if known is not None:
            return known
    if release_mbid:
        for row in rows:
            if _row_release_mbid(row) == release_mbid:
                return row["id"]
    for row in rows:
        if release_title_key(row["title"]) == key:
            stored_id = row['spotify_id'] if namespace == 'spotify' else _row_external_ids(row['external_ids']).get(namespace)
            if provider_id and stored_id and str(stored_id) != provider_id:
                continue  # Same title does not make two provider editions identical.
            if release_mbid and _row_release_mbid(row) not in ("", release_mbid):
                continue  # another MusicBrainz release of the same name (#1299)
            if is_other_release_by_year(conn, row["id"], release_year, file_folder):
                continue  # same name, another year, another folder (#2110)
            if release_mbid:
                _adopt_release_mbid(conn, row["id"], release_mbid)
            if namespace is not None and namespace != "spotify" and provider_id:
                _adopt_external_id(conn, "lib2_albums", row["id"], namespace,
                                   provider_id)
                release_credit.record(conn, row["id"], namespace, provider_id, title=title, asked=False)
            return row["id"]
    # New albums inherit the artist's quality-profile assignment (cascade),
    # mirroring what the explicit assign endpoint does.
    from core.library2.profile_lookup import default_quality_profile_id
    artist_profile = conn.execute(
        "SELECT quality_profile_id FROM lib2_artists WHERE id=?", (artist_id,)
    ).fetchone()
    profile_id = ((artist_profile["quality_profile_id"] if artist_profile else None)
                  or default_quality_profile_id(conn))
    external_json = (json.dumps({namespace: provider_id})
                     if namespace not in (None, "spotify") else "{}")
    cur = conn.execute(
        """INSERT INTO lib2_albums(primary_artist_id, title, album_type, spotify_id,
               external_ids, quality_profile_id, monitored, year)
           VALUES(?,?,?,?,?,?, COALESCE(?, 1), ?)""",
        (artist_id, title, album_type,
         provider_id if namespace == "spotify" else None,
         external_json, profile_id, monitored,
         int(release_year) if release_year else None),
    )
    album_id = cur.lastrowid
    if not album_type_said:
        # read off the release's shape, not a source's word: a provider that
        # does say (enrichment, a discography refresh) may still correct it
        conn.execute("UPDATE lib2_albums SET album_type_known=0 WHERE id=?", (album_id,))
    if release_mbid:
        _adopt_release_mbid(conn, album_id, release_mbid)
    if namespace and provider_id:
        # the payload names this release, no search did: its next song is
        # filed here whoever sings it
        release_credit.record(conn, album_id, namespace, provider_id, title=title, asked=False)
    conn.execute(
        "INSERT OR IGNORE INTO lib2_album_artists(album_id, artist_id, role) "
        "VALUES(?,?, 'primary')", (album_id, artist_id))
    return album_id


def _download_album_image(*albums: Any) -> Optional[str]:
    """The cover the download itself came with, as a link anyone can load."""
    from core.metadata.artwork import usable_remote_image_url
    for album in albums:
        if not isinstance(album, dict):
            continue
        images = album.get("images") if isinstance(album.get("images"), (list, tuple)) else []
        for candidate in (album.get("image_url"), *(
                entry.get("url") if isinstance(entry, dict) else entry for entry in images)):
            url = usable_remote_image_url(candidate if isinstance(candidate, str) else None)
            if url:
                return url
    return None


def _adopt_album_image(conn, album_id: Optional[int], image_url: Optional[str]) -> None:
    """An album with no picture takes the one its download was matched with.

    The album row was made without one and left for enrichment to fill, so the
    tag check that runs right after the import saw "artwork_database: missing"
    and filed a re-tag finding for every track of every new album (#2058).
    A picture already there, or one the user locked, is left alone.
    """
    if not album_id or not image_url:
        return
    conn.execute(
        "UPDATE lib2_albums SET image_url=?, updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND COALESCE(image_url,'')='' AND COALESCE(art_locked,0)=0",
        (image_url, int(album_id)))


def _adopt_release_mbid(conn, album_id: int, release_mbid: str) -> None:
    """Record the file's release id on an album that has none, never
    overwriting one (the same column the embedded-tag reconcile fills)."""
    conn.execute(
        "UPDATE lib2_albums SET musicbrainz_id=? WHERE id=?"
        " AND (musicbrainz_id IS NULL OR musicbrainz_id='')",
        (release_mbid, int(album_id)))
    _adopt_external_id(conn, "lib2_albums", int(album_id), "musicbrainz", release_mbid)


def _record_release_media(conn, album_id: Any, context: Dict[str, Any]) -> None:
    """the tagged release's per-disc formats, on the album's default edition when that
    edition names the same release or none (tagging doesn't follow the album's pin)."""
    formats = context.get("_release_media") if isinstance(context, dict) else None
    if not album_id or not isinstance(formats, list) or not formats:
        return
    try:
        from core.library2.edition_retag import edition_media
        from core.library2.editions import default_edition_id
        edition_id = default_edition_id(conn, int(album_id))
        if edition_id is None:
            return
        stored = json.dumps(edition_media(formats))
        tagged = str((context.get("_embedded_id_tags") or {}).get("MUSICBRAINZ_RELEASE_ID") or "").strip()
        conn.execute(
            "UPDATE lib2_release_editions SET media=?, updated_at=CURRENT_TIMESTAMP"
            " WHERE id=? AND media IS NOT ? AND COALESCE(musicbrainz_id, '') IN ('', ?)",
            (stored, edition_id, stored, tagged))
    except Exception as exc:  # noqa: BLE001 - bookkeeping must not fail an import
        logger.debug("release media not recorded for album %s: %s", album_id, exc)


def _fill_track_length(conn, track_id: int, file_path: str) -> None:
    """Give a track with no length its file's (milliseconds). Never replaces one."""
    try:
        row = conn.execute("SELECT duration FROM lib2_tracks WHERE id=?", (int(track_id),)).fetchone()
        if not row or (row[0] or 0) > 0:
            return
        from core.audio_length import file_length_ms
        length = file_length_ms(file_path)
        if length:
            conn.execute(
                "UPDATE lib2_tracks SET duration=? WHERE id=? AND (duration IS NULL OR duration <= 0)",
                (length, int(track_id)))
    except Exception as exc:  # noqa: BLE001 - a length is never worth failing an import
        logger.debug("track length fill failed (%s): %s", file_path, exc)


def _slot(row: Any) -> tuple:
    return (row["disc_number"] if row["disc_number"] is not None else 1, row["track_number"])


def _closest_first(rows: list, title: str, track_number: Optional[int],
                   disc_number: Optional[int]) -> list:
    """rows that could be the song: the title as written first, then the one
    in the song's own place, then as stored"""
    written = normalize_name(title)
    place = (disc_number if disc_number is not None else 1, track_number)
    return sorted(rows, key=lambda row: (normalize_name(row["title"]) != written,
                                         track_number is None or _slot(row) != place))


def _other_songs(conn, album_id: int, rows: list, title: str, *, singer: Optional[str],
                 track_number: Optional[int], disc_number: Optional[int],
                 namespace: Optional[str], provider_id: Optional[str]) -> set:
    """ids of the rows that are another song of the album under this title:
    the other band's cover on a compilation (``guest_versions.two_songs``), or
    the album's OTHER version of this song: "To the Wilder" when "To the
    Wilder feat. Elle Fanning" comes in (#2950).

    A row is only that when something says so: the album's tracklist names
    both, or the two sit in different places and are different entries at the
    same provider, or (no tracklist to ask) in different places with the row
    already holding a file."""
    from core.library2.guest_versions import (
        Song, _singers, _tracklists, album_has_both, album_songs, differ_by_guest, two_songs)
    if not rows:
        return set()
    from core.library2.title_heals import _tracklists as stored_lists
    song = Song(title, {namespace: provider_id} if namespace and provider_id else {}, _singers([singer]))
    songs, lists = album_songs(conn, album_id), stored_lists(conn, album_id)
    found = {row["id"] for row in rows if two_songs(song, songs[row["id"]], lists)}
    for row in rows:
        if not differ_by_guest(row["title"], title):
            continue
        if album_has_both(conn, album_id, row["title"], title):
            found.add(row["id"])
            continue
        if track_number is None or row["track_number"] is None or \
                _slot(row) == (disc_number if disc_number is not None else 1, track_number):
            continue
        held = (row["spotify_id"] if namespace == "spotify"
                else _row_external_ids(row["external_ids"]).get(namespace) if namespace else None)
        if provider_id and held and str(held) != str(provider_id):
            found.add(row["id"])
        elif not _tracklists(conn, album_id) and conn.execute(
                "SELECT 1 FROM lib2_track_files WHERE track_id=? "
                "AND COALESCE(file_state,'active') NOT IN ('deleted','missing_confirmed') LIMIT 1",
                (row["id"],)).fetchone():
            found.add(row["id"])
    return found


def _find_or_create_track(conn, album_id: int, artist_id: int, title: str, *,
                          track_number: Optional[int],
                          spotify_track_id: Optional[str] = None,
                          disc_number: Optional[int] = None,
                          source: Optional[str] = None,
                          monitored: Optional[int] = None,
                          singer: Optional[str] = None) -> int:
    """``singer``: who sings it, where ``artist_id`` is the album's artist"""
    provider_id = _clean_provider_id(spotify_track_id)
    namespace = _provider_namespace(provider_id, source)
    from core.library2.catalogue_identity import provider_alias
    merged = provider_alias(conn, "track", namespace, provider_id, album_id=album_id)
    if merged is not None:
        return merged
    key = dedup_title_key(title)
    rows = conn.execute(
        "SELECT id, title, track_number, disc_number, spotify_id, external_ids "
        "FROM lib2_tracks WHERE album_id=?",
        (album_id,),
    ).fetchall()
    if provider_id and namespace not in (None, "spotify"):
        for row in rows:
            if _row_external_ids(row["external_ids"]).get(namespace) == provider_id:
                return row["id"]
    if provider_id:
        for row in rows:
            if row["spotify_id"] == provider_id:
                return row["id"]
    # dedup_title_key (§39) drops feat.-annotations so a finished
    # download's title matches a fileless wanted-row that spells the
    # credit differently — without it, a bare exact-title match misses
    # this (the most common real-world case) and creates a duplicate
    # track row whose wanted-row keeps re-downloading forever (G4).
    # an album can hold the song twice though, once with a guest: that one
    # is its own track (#2949, #2950)
    same_song = [row for row in rows if dedup_title_key(row["title"]) == key]
    if singer is None:
        lead = conn.execute("SELECT name FROM lib2_artists WHERE id=?", (artist_id,)).fetchone()
        singer = lead[0] if lead else None
    others = _other_songs(conn, album_id, same_song, title, singer=singer, track_number=track_number,
                          disc_number=disc_number, namespace=namespace, provider_id=provider_id)
    for row in _closest_first(same_song, title, track_number, disc_number):
        if row["id"] not in others:
            if namespace == "spotify" and provider_id and not row["spotify_id"]:
                conn.execute(
                    "UPDATE lib2_tracks SET spotify_id=?, updated_at=CURRENT_TIMESTAMP "
                    "WHERE id=?", (provider_id, row["id"]),
                )
            elif namespace not in (None, "spotify") and provider_id:
                _adopt_external_id(
                    conn, "lib2_tracks", row["id"], namespace, provider_id,
                )
            return row["id"]
    if track_number is not None:
        # a title the catalogue spells differently still finds its position,
        # but only an empty one, and never a different version: "Song E -
        # Radio Edit" at #5 is not the owned "Song E" at #5 (it became that
        # track's primary file and could cost the album cut in a dedup).
        # 3.6.1 gave every download its own row.
        from core.library2.version_words import versions_differ
        wanted_disc = disc_number if disc_number is not None else 1
        for row in rows:
            row_disc = row["disc_number"] if row["disc_number"] is not None else 1
            if row["track_number"] != track_number or row_disc != wanted_disc or row["id"] in others:
                continue
            if versions_differ(row["title"] or "", title or ""):
                continue
            if conn.execute(
                    "SELECT 1 FROM lib2_track_files WHERE track_id=? "
                    "AND COALESCE(file_state,'active') NOT IN ('deleted','missing_confirmed') LIMIT 1",
                    (row["id"],)).fetchone():
                continue
            return row["id"]
    from core.library2.profile_lookup import default_quality_profile_id
    album_profile = conn.execute(
        "SELECT quality_profile_id FROM lib2_albums WHERE id=?", (album_id,)
    ).fetchone()
    profile_id = ((album_profile["quality_profile_id"] if album_profile else None)
                  or default_quality_profile_id(conn))
    cur = conn.execute(
        """INSERT INTO lib2_tracks(album_id, title, track_number, disc_number,
               spotify_id, external_ids, quality_profile_id, monitored)
           VALUES(?,?,?,?,?,?,?, COALESCE(?, 1))""",
        (
            album_id,
            title,
            track_number,
            disc_number if disc_number is not None else 1,
            provider_id if namespace == "spotify" else None,
            json.dumps({namespace: provider_id})
            if namespace not in (None, "spotify") else "{}",
            profile_id,
            monitored,
        ),
    )
    track_id = cur.lastrowid
    conn.execute(
        "INSERT OR IGNORE INTO lib2_track_artists(track_id, artist_id, role, position) "
        "VALUES(?,?, 'primary', 0)", (track_id, artist_id))
    # dd28-10: without an edition row the new track is invisible to every
    # edition-scoped consumer (bundle matching, acquisition catalog) until the
    # next schema-ensure backfill happens to run — and that backfill then pins
    # it to the default edition permanently.
    try:
        from core.library2.editions import attach_track_to_edition
        attach_track_to_edition(conn, track_id)
    except Exception as exc:  # noqa: BLE001 - never fail track creation
        logger.debug("edition attachment failed (track %s): %s", track_id, exc)
    return track_id


def _store_download_credits(conn, track_id: int, ti: Dict[str, Any], source: Optional[str],
                            track_provider_id: Optional[str]) -> int:
    """Keep the artist list the download's source gave for this track, ids
    and all, as that source's credit snapshot: the evidence every later
    credit decision reads, without asking the source again.

    Only a list naming two or more artists with ids: a search result often
    carries just the main artist (Deezer's ``artist``, not its
    ``contributors``), and a one-artist snapshot from it would read as "the
    source credits one artist" and keep the credit fetcher from asking for
    the full list. Only when the track holds that very id at the source: a
    list belongs to its match. Returns how many credits were added; never
    raises."""
    try:
        from core.library2.provider_credits import CREDIT_SOURCES, _credited, link_credited_artists
        from core.library2.worker_support import stored_provider_id

        namespace = _provider_namespace(track_provider_id, source)
        artists = ti.get("artists") if isinstance(ti.get("artists"), list) else []
        if namespace not in CREDIT_SOURCES or len(_credited(artists)) < 2:
            return 0
        if str(stored_provider_id(conn, "track", track_id, namespace) or "") != \
                str(_clean_provider_id(track_provider_id) or ""):
            return 0
        return link_credited_artists(conn, "track", int(track_id), namespace, artists)
    except Exception as exc:  # noqa: BLE001 - a credit list is evidence, never a blocker
        logger.debug("download credits for track %s not kept: %s", track_id, exc)
        return 0


def _add_upgraded_guests(conn, track_id: int, upgraded: Any) -> int:
    """the guests the import's own full credit list names that the library
    lacks (#2486): deezer's search gives the main artist only, the wanted row
    was seeded from it, and Re-tag then proposed stripping the guests the
    file carries. added only when that list holds every artist the library
    already credits, in order, so a catalogue credit from another source is
    never replaced or reordered; each guest is a featured credit after the
    ones there. returns how many were added; never raises"""
    if not isinstance(upgraded, dict) or not isinstance(upgraded.get("artists"), list):
        return 0
    try:
        names = [str(a.get("name") or "").strip() for a in upgraded["artists"] if isinstance(a, dict)]
        names = [n for n in names if n]
        stored = conn.execute(
            "SELECT ar.name, ta.position FROM lib2_track_artists ta "
            "JOIN lib2_artists ar ON ar.id = ta.artist_id WHERE ta.track_id=? ORDER BY ta.position",
            (int(track_id),)).fetchall()
        have = [str(r[0] or "").casefold() for r in stored]
        wanted = [n.casefold() for n in names]
        if not have or len(wanted) <= len(have) or wanted[:len(have)] != have:
            return 0
        position = max(int(r[1] or 0) for r in stored) + 1
        ids = {str(a.get("name") or "").strip().casefold(): str(a.get("id") or "")
               for a in upgraded["artists"] if isinstance(a, dict)}
        added = 0
        for name in names[len(have):]:
            artist_id = _find_or_create_artist(conn, name, spotify_id=ids.get(name.casefold()) or None,
                                               source=upgraded.get("source"))
            if not artist_id:
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO lib2_track_artists(track_id, artist_id, role, position) "
                "VALUES (?, ?, 'featured', ?)", (int(track_id), int(artist_id), position))
            if cur.rowcount:
                added += 1
                position += 1
        return added
    except Exception as exc:  # noqa: BLE001 - a credit is decoration on a match that succeeded
        logger.debug("upgraded guest credits for track %s not added: %s", track_id, exc)
        return 0


# Public aliases for reuse outside this module (§52.8 early materialization,
# core/library2/materialize.py) — same resolve-or-create semantics the
# post-download autolink path above already relies on.
find_or_create_artist = _find_or_create_artist
find_or_create_album = _find_or_create_album
find_or_create_track = _find_or_create_track


def _acoustid_status_for(raw: Any) -> Optional[str]:
    """Map the pipeline's raw AcoustID outcome to the schema's narrower
    ``acoustid_status`` vocabulary. 'disabled'/'error'/unset make no claim
    either way (None) — a hard FAIL never reaches here: it quarantines the
    file and returns before this callback runs."""
    return raw if raw in ("pass", "skip") else None


def _length_asked_for(context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """the title and length the metadata source gave for this song. the
    library's own length can be the file's, so the acoustid scan had none to
    hold a file against and called a right radio edit a wrong download (#3039).
    none for a file without a source, there the length came off the file, and
    none for an upgrade, which can carry the old file's"""
    from core.imports.context import (
        get_import_clean_title, get_import_source, get_import_track_info, get_provider_source_ids)
    from core.imports.upgrade_intent import get_upgrade_intent
    try:
        length_ms = int(get_import_track_info(context).get("duration_ms") or 0)
        title = get_import_clean_title(context, default="")
        if (length_ms <= 0 or not title or get_upgrade_intent(context) is not None
                or not get_import_source(context) or not get_provider_source_ids(context).get("track_id")):
            return None
        return {"title": title, "duration_ms": length_ms}
    except Exception as exc:  # noqa: BLE001 - a missing length only keeps the scan strict
        logger.debug("no source length to keep: %s", exc)
        return None


def _pipeline_result_json(context: Dict[str, Any]) -> str:
    """Deep-dive A7/C4: compact per-file detail that has no dedicated column
    — the AcoustID reason and whether a quality-profile fallback (downsample /
    lossy copy) fired for this file. Built from context keys the pipeline
    already sets; empty when none apply so most rows stay `'{}'`."""
    result: Dict[str, Any] = {}
    message = context.get("_acoustid_message")
    if message:
        result["acoustid_message"] = str(message)
    # The recording identity the import-time check judged, so a later scan can
    # recognise the same recording instead of re-arguing about title/artist
    # strings it reads from different sources than the download did.
    mbids = context.get("_acoustid_recording_mbids")
    if mbids:
        result["acoustid_recording_mbids"] = [str(m) for m in mbids if m]
        # and what the import concluded about them: a later scan may only
        # take "same recording" as confirmation of a file the import passed,
        # never of one it couldn't confirm either (#2886)
        verdict = str(context.get("_acoustid_result") or "").strip().lower()
        if verdict:
            result["acoustid_result"] = verdict
    asked = _length_asked_for(context)
    if asked:
        result["asked_for"] = asked
    version = context.get("_version_mismatch_fallback")
    if version:
        result["version_mismatch_fallback"] = str(version)
    fallbacks = [
        name for name, key in (
            ("downsample", "_quality_fallback_downsample"),
            ("lossy_copy", "_quality_fallback_lossy_copy"),
        ) if context.get(key)
    ]
    if fallbacks:
        result["quality_fallback"] = fallbacks
    return json.dumps(result) if result else "{}"


def _warm_new_artwork(database, conn, album_id: Optional[int]) -> None:
    """Queue artwork for the album this download landed in and its artist."""
    if not album_id:
        return
    try:
        from core.settings import config_manager
        from core.library2.artwork import schedule_missing_artwork
        targets = [("album", int(album_id))]
        row = conn.execute(
            "SELECT primary_artist_id FROM lib2_albums WHERE id=?", (album_id,)
        ).fetchone()
        if row and row["primary_artist_id"]:
            targets.append(("artist", int(row["primary_artist_id"])))
        schedule_missing_artwork(database, config_manager, targets)
    except Exception as e:  # noqa: BLE001
        logger.debug("autolink artwork warm-up skipped: %s", e)


# the end of a peeled numbering when it is a number with only a space after it,
# which may be a word of the name: "99 Problems", "07 - 50 Cent - Many Men". not
# "01 Song", which nobody calls a song, nor "12 - Song" or "1-12 Song"
_BARE_NUMBER = re.compile(r"(?:^|\s)([1-9]\d{0,2})\s+$")
_FRONT_NUMBER = re.compile(r"\s*(\d{1,3})(?!\d)")


def _folder_counts(folder: str, number: int) -> bool:
    """whether the files of a folder are numbered, so ``number`` at the front of
    one is its place: the one before or after it is there, or a "01"."""
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    fronts = (m.group(1) for m in map(_FRONT_NUMBER.match, names) if m)
    return any(front.startswith("0") or abs(int(front) - number) == 1 for front in fronts)


def _split_artist_title(stem: str, folder: str = "") -> tuple[Optional[str], str]:
    """Read ``Artist - Title`` out of a bare filename stem.

    A leading track/disc numbering is peeled first, so ``01 - Song`` yields a
    title and no artist rather than an artist literally called "01". A number
    that may be a word of the name ("99 Problems") is only peeled when the
    files next to it in ``folder`` are numbered too, and it is the first one.
    """
    _number, rest = split_track_numbering(stem)
    bare = _BARE_NUMBER.search(stem[:len(stem) - len(rest)])
    if bare and (stem[:bare.start(1)].strip() or not _folder_counts(folder, int(bare.group(1)))):
        rest = stem[bare.start(1):]
    rest = rest.strip()
    for separator in (" - ", " – ", " — "):
        if separator in rest:
            left, right = rest.split(separator, 1)
            left, right = left.strip(), right.strip()
            if left and right:
                return left, right
    return None, rest


def _fallback_identity(context: Dict[str, Any],
                       file_path: str) -> Optional[Dict[str, Any]]:
    """Best-effort identity for a download that carried no track metadata.

    Simple Downloads (``search_result.is_simple_download``) never have a
    ``track_info`` with title/artist and never a Library-v2 entity id, so
    autolink used to skip them entirely: the file imported, the legacy history
    recorded it, and lib2 never learned it existed — which is precisely what
    later made the orphan detector flag a perfectly legitimate file
    (issues §7).  The 26 July 2026 decision is to materialize instead of
    skipping, so this derives an identity from what the file itself says:

    1. the embedded tags the import pipeline just wrote — ground truth;
    2. the download's own filename, parsed as ``Artist - Title``;
    3. the bare filename stem under :data:`UNKNOWN_ARTIST`, because a visible
       row with a weak name is still better than an invisible file.

    Returns ``None`` only when there is no filename at all to work from.
    """
    tags: Dict[str, Any] = {}
    try:
        tags = read_tag_snapshot(file_path) or {}
    except Exception as exc:  # noqa: BLE001
        logger.debug("fallback tag read failed (%s): %s", file_path, exc)
    title = str(tags.get("title") or "").strip()
    # an album folder's name in either tag is nobody's (#2930)
    from core.text.release_folder import artist_among
    artist = artist_among(tags.get("artist"), tags.get("album_artist"))
    # the release belongs to its album artist ("Various Artists" for a
    # compilation), the performer is the track's credit: 3.6.1 grouped a
    # rescanned folder by album artist, so a compilation stayed one album
    from core.imports.compilation import tagged_album_artist
    album_artist = artist_among(tagged_album_artist(tags, file_path))
    album = str(tags.get("album") or "").strip()

    if not title or not artist:
        search_result = context.get("search_result") or {}
        name = ""
        if isinstance(search_result, dict):
            name = str(search_result.get("filename") or "").strip()
        name = os.path.basename((name or str(file_path or "")).replace("\\", "/"))
        stem = os.path.splitext(name)[0].strip()
        if not stem:
            return None
        parsed_artist, parsed_title = _split_artist_title(stem, os.path.dirname(str(file_path or "")))
        title = title or parsed_title or stem
        artist = artist or parsed_artist or UNKNOWN_ARTIST

    if not title:
        return None
    release_mbid = ""
    if album:
        # the release the tags name keeps same-named releases apart (#1299)
        from core.library.release_identity import read_release_identity
        release_mbid = read_release_identity(file_path)[0]
    return {
        "title": title,
        "artist": artist,
        "album_artist": album_artist or None,
        "album": album or None,
        "release_mbid": release_mbid or None,
        "year": tags.get("year"),
        "track_number": tags.get("track_number"),
        "disc_number": tags.get("disc_number"),
        "isrc": tags.get("isrc"),
    }


def _link_companion_file(
    conn,
    track_id: int,
    file_path: str,
    *,
    derived_from_file_id: Optional[int] = None,
    acquired_quality_json: Optional[str] = None,
    retention_json: Optional[str] = None,
) -> Optional[int]:
    """Record an extra on-disk file that belongs to an already-linked track.

    A generated lossy companion is a derivative of the retained acquisition,
    not an unrelated duplicate.  Persisting that relationship is what lets
    the UI group versions honestly and prevents maintenance from treating it
    as an upgrade candidate of its own.  Idempotent per ``(track_id, path)``;
    does not commit.
    """
    if not file_path or not os.path.exists(file_path):
        return None
    existing = conn.execute(
        "SELECT id FROM lib2_track_files WHERE track_id=? AND path=?",
        (track_id, file_path),
    ).fetchone()
    if existing:
        conn.execute(
            """UPDATE lib2_track_files
                  SET file_role='derivative',
                      derived_from_file_id=COALESCE(?, derived_from_file_id),
                      acquired_quality_json=COALESCE(?, acquired_quality_json),
                      retention_json=COALESCE(?, retention_json),
                      updated_at=CURRENT_TIMESTAMP
                WHERE id=?""",
            (derived_from_file_id, acquired_quality_json, retention_json,
             existing["id"]),
        )
        return existing["id"]
    fmt = file_path.rsplit(".", 1)[-1].lower() if "." in file_path else None
    bitrate = sample_rate = bit_depth = tier = None
    try:
        from core.imports.file_ops import probe_audio_quality
        from core.library2.status import quality_tier
        quality = probe_audio_quality(file_path)
        if quality:
            fmt = quality.format or fmt
            bitrate = quality.bitrate
            sample_rate = quality.sample_rate
            bit_depth = quality.bit_depth
            tier = quality_tier(fmt, bitrate, bit_depth)
    except Exception as exc:  # noqa: BLE001
        logger.debug("companion quality probe failed (%s): %s", file_path, exc)
    try:
        size = os.path.getsize(file_path)
    except OSError:
        size = None
    # The derivative inherits its parent's library. A companion job usually runs
    # with no request and no scope, so asking the ambient scope would drop a
    # profile's transcode into the shared library and split the pair across two
    # of them -- with derived_from_file_id pointing at a row the other side
    # cannot see.
    owner = None
    if derived_from_file_id is not None:
        parent = conn.execute(
            "SELECT owner_profile_id FROM lib2_track_files WHERE id=?",
            (derived_from_file_id,)).fetchone()
        if parent is not None:
            owner = parent[0]
    cur = conn.execute(
        """INSERT INTO lib2_track_files(track_id, path, size, bitrate, sample_rate,
               bit_depth, format, quality_tier, source, import_status,
               file_role, derived_from_file_id, acquired_quality_json,
               retention_json, owner_profile_id)
           VALUES(?,?,?,?,?,?,?,?,'companion','imported','derivative',?,?,?,?)""",
        (track_id, file_path, size, bitrate, sample_rate, bit_depth, fmt, tier,
         derived_from_file_id, acquired_quality_json, retention_json, owner),
    )
    return cur.lastrowid


def context_track_id(context: Dict[str, Any]) -> Optional[Any]:
    """the library song a download was started for, None when it wasn't started
    from one"""
    from core.downloads.origin import _parse_source_info
    ti = context.get("track_info")
    if not (isinstance(ti, dict) and ti):
        ti = context.get("search_result")
    ti = ti if isinstance(ti, dict) else {}
    entity = context.get("lib2_entity") or ti.get("lib2_entity") or {}
    return ((entity.get("track_id") if isinstance(entity, dict) else None)
            or _parse_source_info(ti.get("source_info")).get("lib2_track_id"))


def link_download_into_library_v2(context: Dict[str, Any], *,
                                  raise_on_error: bool = False,
                                  fill_known_tags: bool = False) -> Optional[int]:
    """Link a finished download's file into ``lib2_*``. Returns the file-row id.

    Idempotent: an existing path on the same track is updated, not duplicated.
    Background repair callers keep the historical best-effort default;
    completion paths pass ``raise_on_error=True`` so an import cannot be
    reported successful while its Library-v2 row is missing.

    ``fill_known_tags``: the import pipeline, which just tagged the file,
    has the library fill the tags it left blank (#2217). A re-index of files
    already on disk leaves it off: it never writes a file.
    """
    try:
        from core.settings import config_manager
        # The `library_v2_enabled(config_manager)` call that followed this
        # import was a side-effect-only no-op: the function returns True
        # unconditionally (the cutover is not reversible through config) and
        # its one-time deprecation warning only ever fires when the key is set
        # FALSY -- which on a default install it never is, so the flag stays
        # unset and the call paid for a config read forever, on a path that
        # runs per completed download. One call at boot
        # (core/library2/bootstrap.py) delivers 100% of the warning.
        # The import itself stays: `config_manager` is used further down.

        file_path = context.get("_final_processed_path") or context.get("_final_path")
        if not file_path:
            return None

        # Consume the same source-neutral import contract as every legacy
        # writer.  Auto Import deliberately keeps the canonical release and
        # provider at context level (historically under ``spotify_album`` /
        # ``spotify_artist`` even for non-Spotify providers); treating the
        # narrower track payload as authoritative creates one album per track
        # and guesses foreign ids into Spotify columns.
        from core.imports.context import (
            get_import_context_album,
            get_import_context_artist,
            get_import_source,
            get_provider_source_ids,
        )

        raw_track_info = context.get("track_info")
        has_track_info = isinstance(raw_track_info, dict) and bool(raw_track_info)
        ti = raw_track_info if has_track_info else (context.get("search_result") or {})
        if not isinstance(ti, dict):
            ti = {}
        canonical_album = get_import_context_album(context)
        canonical_artist = get_import_context_artist(context)
        source_ids = get_provider_source_ids(context)

        # A grab that started from Library v2 carries the server-resolved
        # entity (audit P1-16) — the file links to that exact row, no
        # heuristic re-matching. Scheduled Wishlist downloads carry the same
        # ids in source_info; that object survives into this pipeline context.
        lib2_ctx = context.get("lib2_entity") or ti.get("lib2_entity") or {}
        if not isinstance(lib2_ctx, dict):
            lib2_ctx = {}
        from core.downloads.origin import _parse_source_info
        source_info = _parse_source_info(ti.get("source_info"))
        nested_track = ti.get("track_data") or ti.get("spotify_data") or {}
        if not isinstance(nested_track, dict):
            nested_track = {}
        identity_source = _metadata_source(
            ti.get("provider"), ti.get("source"), nested_track.get("provider"),
            nested_track.get("source"), source_info.get("metadata_source"),
            context.get("provider"), get_import_source(context),
        )
        direct_track_id = context_track_id(context)
        direct_album_id = lib2_ctx.get("album_id") or source_info.get("lib2_album_id")

        title = _get(ti, "name", "title")
        artist_name = _primary_artist_name(ti) or _get(canonical_artist, "name")
        fallback: Dict[str, Any] = {}
        if not direct_track_id and not direct_album_id and (not title or not artist_name):
            # issues §7 / status §18: materialize instead of skipping. Without
            # a catalogue row the file is invisible to every native subject
            # query — including the orphan detector, which then reports a file
            # the user legitimately downloaded.
            derived = _fallback_identity(context, file_path)
            if derived is None:
                return None
            fallback = derived
            title = title or fallback["title"]
            artist_name = artist_name or fallback["artist"]
        # Context-level album metadata is canonical.  In particular, the
        # AutoImportWorker puts only ``album_id`` on each track and keeps the
        # real title/type/total under ``spotify_album``.
        # upstream 71c04f6da: the 'Unknown Album' placeholder never becomes a
        # library album; it falls through like an album-less single
        from core.imports.context import has_real_album_name
        album_name = next((name for name in (
            _get(canonical_album, "name", "title"), _get(ti, "album"), fallback.get("album"),
        ) if has_real_album_name(name)), title)

        embedded = context.get("_embedded_id_tags") or {}
        embedded_spotify_id = str(embedded.get("SPOTIFY_TRACK_ID") or "") or None
        # On the fallback path ``ti`` IS the raw search result, whose ``id`` is
        # the *source's* result id, not a music-provider identity — adopting it
        # would write a Soulseek/usenet token into a provider namespace (the
        # §62.4 poisoning the guide forbids). An embedded Spotify tag read off
        # the file itself is a real qualified identity and still counts.
        is_simple_download = bool(ti.get("is_simple_download"))
        # Unqualified ids are still useful to match pre-existing/poisoned
        # compatibility rows, but `_provider_namespace` will never persist
        # them without an authoritative source.
        use_provider_ids = bool(not fallback and not is_simple_download)
        qualified_track_id = _qualified_provider_id(
            identity_source, source_info.get("track_provider_ids"),
            ti.get("provider_ids"), nested_track.get("provider_ids"),
        )
        spotify_track_id = embedded_spotify_id or (
            qualified_track_id or _clean_provider_id(source_ids.get("track_id"))
            if use_provider_ids
            else None
        )
        album_raw = ti.get("album") if isinstance(ti.get("album"), dict) else {}
        qualified_album_id = _qualified_provider_id(
            identity_source, source_info.get("album_provider_ids"),
            canonical_album.get("provider_ids"), canonical_album.get("external_ids"),
            album_raw.get("provider_ids"), album_raw.get("external_ids"),
        )
        spotify_album_id = (
            qualified_album_id
            or _clean_provider_id(source_ids.get("album_id") or album_raw.get("id"))
            if use_provider_ids
            else None
        )
        total_tracks = canonical_album.get("total_tracks") or album_raw.get("total_tracks")
        album_type, album_type_said = _release_kind(
            context, canonical_album.get("album_type") or album_raw.get("album_type"),
            total_tracks, canonical_album.get("duration_ms") or album_raw.get("duration_ms"))
        if not album_type:
            album_type = ("single" if (normalize_name(album_name) == normalize_name(title)
                                       or total_tracks in (1, "1")) else "album")
        track_number = ti.get("track_number") or fallback.get("track_number")
        try:
            track_number = int(track_number) if track_number else None
        except (TypeError, ValueError):
            track_number = None
        disc_number = ti.get("disc_number") or fallback.get("disc_number")
        try:
            disc_number = int(disc_number) if disc_number else None
        except (TypeError, ValueError):
            disc_number = None

        # whose release this is when the name heuristics below file it (a
        # stale direct entity falls through to them too). read before the
        # write transaction opens: it is a file read
        if fallback:
            # a file known by its tags alone: its album artist tag, a whole
            # credit line read as its first artist (#2240)
            release_artist_name = fallback.get("album_artist") or None
            if release_artist_name:
                release_artist_name = (credit_release_artist(release_artist_name, (artist_name,))
                                       or release_artist_name)
        else:
            release_artist_name = _release_artist_name(
                file_path, canonical_album if canonical_album.get("artists") else album_raw,
                artist_name)

        from database.music_database import get_database
        db = get_database()
        with closing(db._get_connection()) as conn:
            track_id = album_id = None
            track_identity_source = "spotify" if embedded_spotify_id else identity_source
            # a row merged into another since the grab: the file goes there
            from core.library2.catalogue_identity import resolve_native_id
            if direct_track_id:
                row = conn.execute(
                    "SELECT id, album_id FROM lib2_tracks WHERE id=?",
                    (resolve_native_id(conn, "track", direct_track_id),)).fetchone()
                if row:
                    track_id, album_id = row["id"], row["album_id"]
            elif direct_album_id:
                row = conn.execute(
                    "SELECT id, primary_artist_id FROM lib2_albums WHERE id=?",
                    (resolve_native_id(conn, "album", direct_album_id),)).fetchone()
                if row and title:
                    album_id = row["id"]
                    track_id = _find_or_create_track(
                        conn, album_id, row["primary_artist_id"], title,
                        track_number=track_number, spotify_track_id=spotify_track_id,
                        disc_number=disc_number, source=track_identity_source, singer=artist_name or "")
            if track_id is None:
                # Entity gone or absent — heuristic name matching as before.
                if not title or not artist_name:
                    return None
                artists = ti.get("artists") if isinstance(ti.get("artists"), list) else []
                primary_artist = artists[0] if artists and isinstance(artists[0], dict) else {}
                # the context's artist ids are the context artist's: the album
                # artist on a wishlist or album grab. they are the track
                # artist's only when they are the same artist; a compilation's
                # is "Various Artists" paired with the singer (#2229)
                context_artist_name = _get(canonical_artist, "name")
                same_artist = (not context_artist_name
                               or normalize_name(context_artist_name) == normalize_name(artist_name))
                context_ids = ((canonical_artist.get("provider_ids"),
                                canonical_artist.get("external_ids")) if same_artist else ())
                qualified_artist_id = _qualified_provider_id(
                    identity_source, *context_ids, primary_artist.get("provider_ids"),
                    primary_artist.get("external_ids"),
                )
                context_artist_id = (_clean_provider_id(source_ids.get("artist_id"))
                                     if same_artist else None)
                chosen_artist_id = (
                    qualified_artist_id
                    or context_artist_id
                    or _primary_artist_provider_id(ti)
                    or None
                ) if use_provider_ids else None
                artist_id = _find_or_create_artist(
                    conn,
                    artist_name,
                    spotify_id=chosen_artist_id,
                    source=identity_source,
                    # every name this download gives that id: the id is the
                    # artist's only when they all are this artist (#2762)
                    id_names=_download_id_names(context, chosen_artist_id,
                                                source=identity_source),
                )
                if artist_id is None:
                    return None
                # A derived identity is an observation, never an acquisition
                # intent: rows minted from tags/filename -- or from a file a
                # media-server scan found -- start unmonitored so a guessed
                # "Unknown Artist" title can't enter the wanted projection and
                # send the pipeline hunting for it. Matching an existing row
                # leaves that row's own monitoring untouched.
                derived_monitored = 0 if fallback or context.get("_scan_discovered") else None
                release_artist_id = artist_id
                album_artist_name = release_artist_name
                if (album_artist_name and normalize_name(album_artist_name)
                        != normalize_name(artist_name or "")):
                    release_artist_id = _find_or_create_artist(
                        conn, album_artist_name, spotify_id=None,
                        source=identity_source) or artist_id
                # a file known only by its tags (a scan, a simple download)
                # brings its year and folder: weezer's three self-titled
                # albums share a name and nothing else (#2110)
                tag_identity = fallback or (ti if context.get("_scan_discovered") else {})
                album_id = _find_or_create_album(
                    conn, release_artist_id, album_name,
                    album_type=album_type, spotify_album_id=spotify_album_id,
                    source=identity_source, monitored=derived_monitored,
                    release_mbid=tag_identity.get("release_mbid"),
                    release_year=tag_identity.get("year"),
                    file_folder=os.path.dirname(str(file_path)),
                    album_type_said=album_type_said,
                    song_id=spotify_track_id if track_identity_source == identity_source else None)
                track_id = _find_or_create_track(
                    conn, album_id, artist_id, title,
                    track_number=track_number, spotify_track_id=spotify_track_id,
                    disc_number=disc_number, source=track_identity_source,
                    monitored=derived_monitored)
                if release_artist_id != artist_id and track_id:
                    # the performer of a compilation track, as the rows the
                    # player, stats and presence checks read show it
                    conn.execute(
                        "UPDATE lib2_tracks SET track_artist=COALESCE(NULLIF(track_artist,''), ?) "
                        "WHERE id=?", (artist_name, track_id))

            if track_id and use_provider_ids:
                _store_download_credits(conn, track_id, ti, identity_source, spotify_track_id)
            if track_id:
                _add_upgraded_guests(conn, track_id, context.get("_source_track_credits"))

            if not fallback:
                _adopt_album_image(conn, album_id, _download_album_image(canonical_album, album_raw))
                # how this download filed the release, for a later reorganize
                from core.library2.reorganize_plan import record_filed_release
                record_filed_release(conn, album_id, context)
                _record_release_media(conn, album_id, context)
            elif fallback.get("isrc"):
                # identified from its own tags (the standalone full refresh,
                # a simple download): its isrc comes along (#1921)
                from core.library2.tag_cache import adopt_track_isrc
                adopt_track_isrc(conn, track_id, fallback["isrc"])

            if track_id:
                # #2465: the standalone import never stored a length, so every
                # scanned song had none. only an empty one is filled
                _fill_track_length(conn, track_id, file_path)

            fmt = file_path.rsplit(".", 1)[-1].lower() if "." in file_path else None
            bitrate = sample_rate = bit_depth = None
            tier = None
            try:
                from core.imports.file_ops import probe_audio_quality
                from core.library2.status import quality_tier
                quality = probe_audio_quality(file_path)
                if quality:
                    fmt = quality.format or fmt
                    bitrate = quality.bitrate
                    sample_rate = quality.sample_rate
                    bit_depth = quality.bit_depth
                    tier = quality_tier(fmt, bitrate, bit_depth)
            except Exception as e:  # noqa: BLE001
                logger.debug("autolink quality probe failed (%s): %s", file_path, e)
            try:
                size = os.path.getsize(file_path)
            except OSError:
                size = None
            source = str(context.get("username") or "") or None
            # Deep-dive A7/C4: the ONE callback every finished download (grabbed
            # via wishlist, manual search, or watchlist) passes through — the
            # verification badge and AcoustID/quality-fallback detail were
            # computed upstream this same pipeline run but never made it onto
            # the file row for autolink-created files, leaving the Info-tab
            # lifecycle UI permanently empty for "the normal case today".
            verification_status = context.get("_verification_status")
            acoustid_status = _acoustid_status_for(context.get("_acoustid_result"))
            pipeline_result_json = _pipeline_result_json(context)
            from core.quality.model import AudioQuality
            from core.quality.retention import (
                ACQUIRED_QUALITY_CONTEXT_KEY,
                RETENTION_CONTEXT_KEY,
                quality_json,
                transforms_json,
            )
            raw_acquired = context.get(ACQUIRED_QUALITY_CONTEXT_KEY)
            try:
                acquired_quality_json = quality_json(
                    AudioQuality.from_dict(raw_acquired)
                    if isinstance(raw_acquired, dict) else raw_acquired
                )
            except (AttributeError, TypeError, ValueError):
                acquired_quality_json = None
            retention_json = transforms_json(context.get(RETENTION_CONTEXT_KEY))
            provenance_present = (
                raw_acquired is not None
                or isinstance(context.get(RETENTION_CONTEXT_KEY), list)
            )
            destructive_retention = any(
                isinstance(step, dict) and bool(step.get("source_replaced"))
                for step in (context.get(RETENTION_CONTEXT_KEY) or [])
            )
            main_file_role = "derivative" if destructive_retention else "master"

            # any spelling of the path: the same file must not get a second row
            from core.library2.track_files import path_spellings
            _forms = path_spellings(file_path)
            existing = conn.execute(
                "SELECT id, COALESCE(file_state,'active') AS file_state"
                "  FROM lib2_track_files WHERE track_id=?"
                f" AND path IN ({','.join('?' * len(_forms))})"
                " ORDER BY (COALESCE(file_state,'active')='deleted'), id LIMIT 1",
                (track_id, *_forms),
            ).fetchone()
            if existing:
                conn.execute(
                    """UPDATE lib2_track_files SET size=COALESCE(?, size),
                           bitrate=COALESCE(?, bitrate), sample_rate=COALESCE(?, sample_rate),
                           bit_depth=COALESCE(?, bit_depth), format=COALESCE(?, format),
                           quality_tier=COALESCE(?, quality_tier),
                           verification_status=COALESCE(?, verification_status),
                           acoustid_status=COALESCE(?, acoustid_status),
                           pipeline_result_json=?,
                           file_role=CASE WHEN ? THEN ? ELSE file_role END,
                           derived_from_file_id=CASE WHEN ? THEN NULL
                                                    ELSE derived_from_file_id END,
                           acquired_quality_json=CASE WHEN ? THEN ?
                                                      ELSE acquired_quality_json END,
                           retention_json=CASE WHEN ? THEN ? ELSE retention_json END,
                           updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                    (size, bitrate, sample_rate, bit_depth, fmt, tier,
                     verification_status, acoustid_status, pipeline_result_json,
                     provenance_present, main_file_role,
                     provenance_present,
                     provenance_present, acquired_quality_json,
                     provenance_present, retention_json,
                     existing["id"]),
                )
                file_id = existing["id"]
                # FI-02: a re-import onto a path whose row was retired (deleted
                # by the file-delete flow, or marked missing by a scan) updated
                # the quality columns and left the row retired. The bytes were
                # at the destination, but the registration gate found no active
                # file, `primary_file_row` did not read the row at all, and the
                # library scan excluded it — while the exception recovery took
                # the returned id as proof of success. `retire_replaced_files`
                # skips the keep_path and the primary triggers only choose
                # among live rows, so nothing else brings it back. The other
                # writer (`media_server_sync._upsert_file`) has always
                # reactivated here; this is the same rule for the writer every
                # non-SoulSync install actually uses.
                if str(existing["file_state"] or "active") != "active":
                    from core.library2.track_files import set_file_state
                    conn.execute(
                        "UPDATE lib2_track_files"
                        "   SET missing_since=NULL, missing_scan_count=0"
                        " WHERE id=?", (file_id,))
                    set_file_state(conn, int(file_id), "active")
                    logger.info(
                        "Library: reactivated file row %s for re-imported "
                        "path %s (was %s)",
                        file_id, file_path, existing["file_state"])
            else:
                # The library the download was decided for -- the same answer
                # the path builder used, so the row and the file agree. The
                # folder triggers (library_roots) re-derive it from the path
                # anyway; this is what a path under no known folder keeps.
                from core.imports.paths import import_owner_id
                cur = conn.execute(
                    """INSERT INTO lib2_track_files(track_id, path, size, bitrate,
                           sample_rate, bit_depth, format, quality_tier, source,
                           verification_status, acoustid_status, pipeline_result_json,
                           file_role, acquired_quality_json, retention_json,
                           owner_profile_id, import_status)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'imported')""",
                    (track_id, file_path, size, bitrate, sample_rate, bit_depth,
                     fmt, tier, source,
                     verification_status, acoustid_status, pipeline_result_json,
                     main_file_role, acquired_quality_json, retention_json,
                     import_owner_id(context)),
                )
                file_id = cur.lastrowid
            # dd28-40: a retained lossless original next to a generated lossy
            # copy is a second file of the SAME track, not an orphan.
            for companion in (context.get("_companion_file_paths") or []):
                try:
                    _link_companion_file(
                        conn,
                        track_id,
                        str(companion),
                        derived_from_file_id=file_id,
                        acquired_quality_json=acquired_quality_json,
                        retention_json=retention_json,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.debug("companion file link failed (%s): %s", companion, exc)
            # dd28-08: an upgrade/enhance/redownload writes a NEW path and
            # deletes the old file. Without this, the stale row stayed
            # is_primary/active and every lib2 read path kept working against a
            # file that no longer exists.
            try:
                from core.library2.track_files import retire_replaced_files
                replaced = context.get("_replaced_file_paths") or []
                retire_replaced_files(
                    conn, track_id,
                    keep_path=file_path,
                    removed_paths=replaced if isinstance(replaced, (list, tuple, set)) else [],
                    config_manager=config_manager,
                )
            except Exception as exc:  # noqa: BLE001 - never fail the link
                logger.debug("replaced-file retirement failed (track %s): %s", track_id, exc)
            # The album now owns a real file — a provider-only discography row
            # must graduate to the library, or "My Library" (which filters on
            # origin/monitored) would hide an album whose file exists.
            conn.execute(
                "UPDATE lib2_albums SET origin='library', updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND origin='discography'", (album_id,))
            # Heuristic auto-link can create a catalog track outside importer/
            # tracklist flows; materialize its wanted state before commit so
            # projection consumers never silently miss the new row.
            #
            # SYNC-04: `recompute_wanted`'s `profile_id` is the USER profile
            # that owns the monitoring intent — `ADMIN_PROFILE_ID`, what every
            # regular Library-v2 consumer reads. It was being handed the
            # default QUALITY profile id, a different namespace entirely. With a
            # default quality profile of anything but 1 the new track got its
            # projection filed under a profile nobody queries: the admin status
            # reported it missing, `track_wanted_states` raised "stale", and
            # `list_cutoff_unmet` never saw an MP3 that needed upgrading. The
            # quality profile stays where it belongs — in the quality cascade
            # `effective_profile_id` resolves.
            from core.library2 import ADMIN_PROFILE_ID
            from core.library2.track_files import rank_files_by_profile
            from core.library2.wanted import recompute_wanted
            # a second copy: the profile decides which one is primary
            rank_files_by_profile(conn, [track_id])
            recompute_wanted(conn, profile_id=ADMIN_PROFILE_ID,
                             track_ids=[track_id])
            # and the intent of the library the file went into (#1199)
            _owner = conn.execute("SELECT owner_profile_id FROM lib2_track_files WHERE id=?",
                                  (file_id,)).fetchone()
            if _owner and _owner[0]:
                recompute_wanted(conn, profile_id=int(_owner[0]), track_ids=[track_id])
            if context.get('_monitor_album_extra') is True:
                from core.library2.import_monitor import monitor_imported_extra
                monitor_imported_extra(conn, track_id, context)
            # a file for a release only an alias listed (#2948). asked from the
            # track: a grab that names its album never looked up an artist
            from core.library2.alias_filing import settle
            _holder = conn.execute(
                "SELECT al.primary_artist_id FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id"
                " WHERE t.id=?", (track_id,)).fetchone()
            if _holder and _holder[0]:
                settle(conn, int(_holder[0]))
            conn.commit()
            # perf25-04: an artist/album born from a finished download is not
            # covered by the last precache run, so warm its artwork now instead
            # of leaving the first browse on the cold path.
            _warm_new_artwork(db, conn, album_id)
            if fill_known_tags:
                # #3217: the genre this import decided, for the album too
                from core.library2.one_genre import settle as settle_genre
                _companions = [str(p) for p in context.get('_companion_file_paths') or []]
                settle_genre(db, [file_id, *(r[0] for p in _companions for r in conn.execute(
                    "SELECT id FROM lib2_track_files WHERE path=?", (p,)).fetchall())], context)
            from core.library2.validation import refresh_imported_metadata
            context['_metadata_status'] = refresh_imported_metadata(
                db, [file_path, *(context.get('_companion_file_paths') or [])],
                fill_blanks=fill_known_tags)
            logger.info("Library auto-linked download: %s → track %s (file %s)",
                        os.path.basename(str(file_path)), track_id, file_id)
            return file_id
    except Exception as e:  # noqa: BLE001
        logger.debug("library autolink failed: %s", e)
        if raise_on_error:
            raise
        return None


__all__ = [
    "find_or_create_album",
    "find_or_create_artist",
    "find_or_create_track",
    "link_download_into_library_v2",
]
