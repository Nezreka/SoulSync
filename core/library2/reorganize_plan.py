"""Where a Library-v2 album's files belong, computed from the catalogue alone.

Reorganize used to answer this by asking a metadata provider for the album's
tracklist and naming files after what came back. The library's own values were
pulled in one exception at a time — ``_keep_user_casing`` for the album name
(#1078), again for the track title (#1078), ``_keep_user_year`` for the year
(#1080). Three patches, each added after a report, each saying the same thing:
where the catalogue and the provider disagreed, the catalogue was right.

So this planner reads the catalogue and nothing else. Consequences, all
intended:

* An album with no stored source id is reorganizable. The old planner refused
  it outright (``status: 'no_source_id'``) — for an operation that moves a
  file, which needs no provider at all.
* The plan is offline. No 4.4s preview, and no ``Invalid base62 id`` 400s from
  candidate ids that were never Spotify's to begin with.
* The filename matches what the Library page shows, hand-set titles included,
  because both read through the same ``project_metadata`` override layer.
* ``total_discs`` comes from the discs the catalogue knows rather than from a
  live tracklist, which is how a half-downloaded album's layout oscillated
  between ``Disc N/`` and flat (#1080).

The cost is stated rather than hidden: a manual match no longer changes the
path by itself. Re-tag moves a provider's values into the catalogue;
reorganize applies the template to what the catalogue says.

The path is still built by ``core.imports.paths.build_final_path_for_track``
through the same context shape post-processing uses, so a reorganize
destination and a fresh download's destination cannot drift apart.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from typing import Any, Callable, Dict, List, Optional

from core.library2.release_dates import album_release_date
from utils.logging_config import get_logger

logger = get_logger("library2.reorganize_plan")


FILED_RELEASE_KEY = "_filed_release"


def record_filed_release(conn, album_id: Any, context: Any) -> None:
    """Remember on the album how this download filed the release.

    The path builder stashes the inputs of its release-type decision on the
    import context (``_filed_release``): the source's type, the track count,
    which source said it and whether the artist-page section locked it. The
    catalogue alone cannot reproduce that -- it keeps one ``album_type`` and
    neither the source nor the lock -- so a reorganize would re-judge the
    release and move it. Secondary types (Live, Soundtrack, ...) fill an empty
    ``secondary_types`` so ``$atypes`` keeps its labels. Its date and artists
    are for the next song of it while the source is down
    (``release_credit.known_release``): a song that names neither leaves them.
    Never raises.
    """
    filed = context.get(FILED_RELEASE_KEY) if isinstance(context, dict) else None
    if not album_id or not isinstance(filed, dict) or not filed.get("type"):
        return
    try:
        payload = {
            "type": str(filed.get("type") or "album").strip().lower(),
            "total_tracks": int(filed.get("total_tracks") or 0),
            "source": str(filed.get("source") or ""),
            "locked": bool(filed.get("locked")),
            "disambiguation": str(filed.get("disambiguation") or "").strip(),
        }
        before = conn.execute("SELECT CASE WHEN json_valid(filed_release) THEN filed_release END"
                              " FROM lib2_albums WHERE id=?", (int(album_id),)).fetchone()
        before = json.loads(before[0] or "{}") if before else {}
        payload.update({key: said for key in ("release_date", "artists")
                        if (said := filed.get(key) or before.get(key))})
        conn.execute("UPDATE lib2_albums SET filed_release=? WHERE id=?",
                     (json.dumps(payload), int(album_id)))
        secondary = [str(v) for v in (filed.get("secondary_types") or []) if v]
        if secondary:
            conn.execute(
                "UPDATE lib2_albums SET secondary_types=? WHERE id=?"
                " AND COALESCE(secondary_types, '[]') IN ('', '[]')",
                (json.dumps(secondary), int(album_id)))
    except Exception as exc:  # noqa: BLE001 - bookkeeping must not fail an import
        logger.debug("filed release not recorded for album %s: %s", album_id, exc)


def _filing(album_row: Any, album: Dict[str, Any]) -> Dict[str, Any]:
    """How a reorganize judges the release type, in this order:

    1. a type the user set by hand (an override): the section, used as-is;
    2. how the last download filed it: the same inputs, so the same folder;
    3. otherwise the catalogue type split by the release's track count.
    """
    base_type = str(album_row["album_type"] or "album").strip().lower() or "album"
    effective_type = str(album.get("album_type") or base_type).strip().lower() or base_type
    try:
        filed = json.loads(album_row["filed_release"] or "{}")
    except (TypeError, ValueError, IndexError, KeyError):
        filed = {}
    # #1299: None means nothing recorded (a download from before it was kept,
    # or an upgraded 3.6.1 library): the files' own tag answers then
    recorded = (str(filed.get("disambiguation") or "").strip()
                if isinstance(filed, dict) and "disambiguation" in filed else None)
    if effective_type != base_type:
        return {"type": effective_type, "source": "", "locked": True, "total_tracks": 0,
                "disambiguation": recorded}
    if isinstance(filed, dict) and filed.get("type"):
        return {
            "type": str(filed["type"]).strip().lower(),
            "source": str(filed.get("source") or ""),
            "locked": bool(filed.get("locked")),
            "total_tracks": int(filed.get("total_tracks") or 0),
            "duration_ms": int(filed.get("duration_ms") or 0),
            "disambiguation": recorded,
        }
    return {"type": base_type, "source": "tags", "locked": None, "total_tracks": 0,
            "disambiguation": recorded}


def _lossy_companion_exts(conn) -> set:
    """The extensions any enabled lossy-copy setting writes (global or a
    quality profile), read through this connection."""
    from core.library.duplicate_rules import LOSSY_CODEC_EXTS
    exts: set = set()
    try:
        from core.settings import config_manager
        if config_manager.get("lossy_copy.enabled", False):
            codec = str(config_manager.get("lossy_copy.codec", "mp3")).lower()
            exts.add(LOSSY_CODEC_EXTS.get(codec, ".mp3"))
    except Exception as e:  # noqa: BLE001 - optional
        logger.debug("lossy copy setting not read: %s", e)
    try:
        for (codec,) in conn.execute(
                "SELECT lossy_copy_codec FROM quality_profiles WHERE lossy_copy_enabled = 1"):
            exts.add(LOSSY_CODEC_EXTS.get(str(codec or "mp3").lower(), ".mp3"))
    except Exception as e:  # noqa: BLE001 - an older schema has no profiles
        logger.debug("quality profile lossy codecs not read: %s", e)
    return exts


def _uncatalogued_lossy_twins(conn, resolved: str, planned: list,
                              resolve_file_path_fn=None) -> list:
    """Same-named files beside ``resolved`` that no file row knows and that
    the lossy-copy setting explains as the lossless/lossy pair of it. They
    move with the track and keep no catalogue row (``file_id`` None)."""
    from core.library.duplicate_rules import is_lossy_companion_pair
    from core.library_reorganize import _AUDIO_EXTS
    exts = _lossy_companion_exts(conn)
    if not exts or not resolved:
        return []
    folder = os.path.dirname(resolved)
    stem = os.path.splitext(os.path.basename(resolved))[0]
    taken = {os.path.normcase(os.path.abspath(f["current_path_abs"])) for f in planned}
    taken.add(os.path.normcase(os.path.abspath(resolved)))
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    twins = []
    for name in sorted(names):
        candidate = os.path.join(folder, name)
        cand_stem, cand_ext = os.path.splitext(name)
        if (cand_stem.lower() != stem.lower() or cand_ext.lower() not in _AUDIO_EXTS
                or os.path.normcase(os.path.abspath(candidate)) in taken
                or not os.path.isfile(candidate)
                or not is_lossy_companion_pair(resolved, candidate, exts)):
            continue
        if _catalogued(conn, candidate, name, resolve_file_path_fn):
            continue  # some track's file: never ours to move as a twin
        twins.append({"file_id": None, "source_db_path": None,
                      "current_path_abs": candidate, "uncatalogued": True})
    return twins


def _catalogued(conn, local_path: str, name: str, resolve_file_path_fn) -> bool:
    """Whether any file row resolves to ``local_path``. Stored paths are the
    server's view (a Windows drive path, a container path), so the rows ending
    in the same file name are resolved and compared, as the planner resolves
    its own."""
    escaped = name.replace(BACK, BACK + BACK).replace("%", BACK + "%").replace("_", BACK + "_")
    target = os.path.normcase(os.path.abspath(local_path))
    for (path,) in conn.execute(
            "SELECT path FROM lib2_track_files WHERE path LIKE ? ESCAPE ?",
            (f"%{escaped}", BACK)):
        resolved = resolve_file_path_fn(path) if resolve_file_path_fn else path
        if resolved and os.path.normcase(os.path.abspath(resolved)) == target:
            return True
    return False


BACK = chr(92)  # the LIKE escape character (a backslash)


def _tagged_disambiguation(tracks: List[Dict[str, Any]],
                           resolve_file_path_fn: Callable[[Optional[str]], Optional[str]]) -> str:
    """The release disambiguation off the album's own files (MusicBrainz's
    MUSICBRAINZ_ALBUMCOMMENT), as 3.6.1's reorganize read it. One readable
    file answers: a release's files carry the same release tags."""
    from core.library.release_identity import read_release_identity

    for track in tracks:
        resolved = resolve_file_path_fn(track.get("file_path")) if track.get("file_path") else None
        if resolved and os.path.isfile(resolved):
            return (read_release_identity(resolved)[1] or "").strip()
    return ""


def _tagged_year(conn, album_id: int) -> Optional[int]:
    """the year the album's files are tagged with (year, else original date):
    the most common one, when any file has one"""
    from collections import Counter

    counts: Counter = Counter()
    try:
        rows = conn.execute(
            """SELECT tf.tags_json FROM lib2_track_files tf
                 JOIN lib2_tracks t ON t.id = tf.track_id
                WHERE t.album_id = ? AND tf.tags_json IS NOT NULL AND tf.tags_json <> '{}'
                  AND COALESCE(tf.file_state,'active') NOT IN ('missing_confirmed','deleted')""",
            (int(album_id),),
        ).fetchall()
    except Exception:  # noqa: BLE001 - no tags to go on
        return None
    for (raw,) in rows:
        try:
            tags = json.loads(raw or "{}") or {}
        except (TypeError, ValueError):
            continue
        for key in ("year", "date", "original_date", "originaldate"):
            m = re.match(r"\s*(\d{4})", str(tags.get(key) or ""))
            if m and 1000 <= int(m.group(1)) <= 2999:
                counts[int(m.group(1))] += 1
                break
    return counts.most_common(1)[0][0] if counts else None


def _edition_media(conn, album_id: int, edition_id: Any,
                   cache: Dict[Any, List[Optional[str]]]) -> List[Optional[str]]:
    """per-disc formats of the track's edition, else the album's default edition
    (a hand-set ``media`` wins); [] when neither knows."""
    key = int(edition_id) if edition_id else None
    if key in cache:
        return cache[key]
    row = None
    if key is not None:
        # a moved track's binding to its old album's edition is no binding
        row = conn.execute(
            "SELECT id, media FROM lib2_release_editions WHERE id=? AND release_group_id=?",
            (key, int(album_id))).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT id, media FROM lib2_release_editions WHERE release_group_id=?"
            " AND is_default=1 ORDER BY id LIMIT 1", (int(album_id),)).fetchone()
    media: List[Optional[str]] = []
    if row is not None:
        try:
            stored = json.loads(row["media"] or "[]")
        except (TypeError, ValueError):
            stored = []
        media = _media_by_disc(
            _effective(conn, "release_edition", row["id"], {"media": stored}).get("media"))
    cache[key] = media
    return media


def _media_by_disc(value: Any) -> List[Optional[str]]:
    """stored media as one format per disc (disc k at index k-1, None for a disc no entry
    names); an entry without a usable disc keeps its place; the first per disc wins."""
    if not isinstance(value, list):
        return []
    placed: Dict[int, str] = {}
    for position, entry in enumerate(value, 1):
        disc = position
        if isinstance(entry, dict):
            text = entry.get("format")
            raw = entry.get("disc")
            if not isinstance(raw, bool):
                try:
                    disc = int(raw) if int(raw) > 0 else position
                except (TypeError, ValueError):
                    disc = position
        else:
            text = entry
        placed.setdefault(disc, str(text or "").strip())
    return [placed.get(disc) for disc in range(1, max(placed, default=0) + 1)]


def _tagged_media(path: str) -> str:
    """The file's own MEDIA tag, "" when it has none or can't be read."""
    from core.metadata.musicbrainz_tags import tagged_media
    return tagged_media(path)


def _album_row(conn, album_id: int):
    return conn.execute(
        """SELECT al.id, al.title, al.year, al.release_date, al.album_type,
                  al.secondary_types, al.filed_release,
                  al.image_url, al.spotify_id, al.primary_artist_id,
                  al.expected_track_count, al.track_count, al.explicit,
                  ar.name AS artist_name, ar.musicbrainz_id AS artist_musicbrainz_id
             FROM lib2_albums al
             LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
            WHERE al.id = ?""",
        (int(album_id),),
    ).fetchone()


def _position_by_title(conn, album_id: int, title: str):
    """(track, disc) the album's editions give a recording of this title, when
    exactly one numbered position does; None otherwise"""
    from core.library2.recording_links import normalize_title
    key = normalize_title(title or "")
    if not key:
        return None
    found = set()
    for row in conn.execute(
            """SELECT COALESCE(rt.title_override, r.title) AS title, rt.track_number, rt.disc_number
                 FROM lib2_release_tracks rt
                 JOIN lib2_release_editions e ON e.id = rt.release_edition_id
                 JOIN lib2_recordings r ON r.id = rt.recording_id
                WHERE e.release_group_id = ? AND COALESCE(rt.track_number, 0) > 0""",
            (int(album_id),)):
        if normalize_title(row["title"] or "") == key:
            found.add((int(row["track_number"]), int(row["disc_number"] or 1)))
    return found.pop() if len(found) == 1 else None


def _track_rows(conn, album_id: int) -> List[Any]:
    """The album's tracks with their primary file, catalogue order.

    Retain positions without usable files for release/disc counts; the planner
    filters them out before creating move entries.
    """
    from core.library2.sql_util import owner_clause
    from core.library2.track_files import primary_order

    # the file of the library this runs in: a reorganize never moves another
    # library's copy into this library's folder (#1199)
    return conn.execute(
        f"""SELECT t.id, t.title, t.track_number, t.disc_number, t.explicit,
                   selected.id AS file_id, selected.path AS file_path
              FROM lib2_tracks t
              LEFT JOIN lib2_track_files selected ON selected.id =
                   (SELECT tf.id FROM lib2_track_files tf
                     WHERE tf.track_id = t.id AND tf.path IS NOT NULL AND tf.path <> ''
                       AND COALESCE(tf.file_state,'active')
                           NOT IN ('missing_confirmed','deleted')
                       {owner_clause(column="tf.owner_profile_id")}
                     ORDER BY {primary_order('tf')} LIMIT 1)
             WHERE t.album_id = ?
             ORDER BY COALESCE(t.disc_number,1), t.track_number, t.id""",
        (int(album_id),),
    ).fetchall()


def _effective(conn, entity_type: str, entity_id: Any, fields: Dict[str, Any]) -> Dict[str, Any]:
    """``fields`` with this entity's hand-set values on top.

    The same projection ``queries._serialize_track`` uses, so the name on disk
    and the name on the page are the same string by construction.
    """
    from core.library2.metadata_overrides import project_metadata

    if not entity_id:
        return dict(fields)
    try:
        effective, _overrides = project_metadata(
            conn, entity_type=entity_type, entity_id=int(entity_id),
            provider_fields=fields,
        )
        return effective
    except Exception as exc:  # noqa: BLE001 - a planner never fails on the override layer
        logger.debug("override projection skipped for %s %s: %s",
                     entity_type, entity_id, exc)
        return dict(fields)


def _credited_artists(conn, track_id: int) -> List[str]:
    rows = conn.execute(
        """SELECT ar.id, ar.name FROM lib2_track_artists ta
             JOIN lib2_artists ar ON ar.id = ta.artist_id
            WHERE ta.track_id = ? ORDER BY ta.position""",
        (int(track_id),),
    ).fetchall()
    # ARCH-04: a corrected artist name is an override on the artist, and the
    # path has to be built from the same effective value the page shows.
    from core.library2.metadata_overrides import effective_artist_names

    names = effective_artist_names(conn, [r["id"] for r in rows])
    return [n for n in (names.get(int(r["id"]), r["name"]) for r in rows) if n]


def _track_performers(conn, track_id: int, album_artist: str) -> List[str]:
    """who $artist names: the track's performer, the same credit the ARTIST
    tag carries. a compilation track is credited to its album artist first
    ("Various Artists", then the performer), and the planner took that first
    credit, so a reorganize renamed "10 - Super Frika - Love Satisfaction"
    to "10 - Various Artists - Love Satisfaction" (pertti). the album artist
    stays $albumartist."""
    from core.imports.compilation import is_various_artists_name
    from core.library2.retag import _performers

    credited = _credited_artists(conn, track_id)
    row = conn.execute("SELECT track_artist FROM lib2_tracks WHERE id=?",
                       (int(track_id),)).fetchone()
    own = str((row[0] if row else "") or "").strip()
    performers = _performers(credited, album_artist, own)
    # "various artists" is never a performer when the track names one
    performers = [a for a in performers if not is_various_artists_name(a)] or performers
    if own and not is_various_artists_name(own) and all(
            is_various_artists_name(a) for a in performers):
        # credited to the various-artists name alone, the file's own artist
        # tag names who sings it
        return [own]
    return performers


def _templates_use(*tokens: str, keys: Optional[tuple] = None) -> bool:
    """any naming template (of ``keys``, else all) holds one of ``tokens``; True if unreadable."""
    try:
        from core.imports.paths import _get_config_manager
        templates = _get_config_manager().get("file_organization.templates", {}) or {}
        if keys is not None:
            templates = {k: templates.get(k) for k in keys}
        return any(token in str(t or "") for t in templates.values() for token in tokens)
    except Exception:  # noqa: BLE001 - see docstring
        return True


def _templates_use_quality() -> bool:
    """any naming template uses $quality (#2195)."""
    return _templates_use("$quality")


def _flag(value: Any) -> Optional[bool]:
    if value is None or value == "":
        return None
    try:
        return bool(int(value))
    except (TypeError, ValueError):
        return None


def _exact_upload_id(conn, track_id: Any, file_path: Any) -> Optional[str]:
    """the exact soundcloud id whose import the file being planned is, from
    the manual match the import recorded (wishlist/resolution._record_exact_
    match), any profile's: a reorganize moves the library's file, not a
    profile's. only when ``file_path`` is the match's own file (the path it
    stored, or, moved since, a file named with the upload's id): the catalogue
    can file the upload as a second file of the original's track, and the
    original's file is no upload. a media-server ('server') match holds the
    server's id, not this one."""
    from core.library2.track_files import path_identity
    from core.wishlist.soundcloud_exact import carries_upload_id, is_exact_id, sc_id_of
    try:
        rows = conn.execute(
            "SELECT source_track_id, library_file_path FROM manual_library_track_matches "
            "WHERE library_track_id = ? AND source_track_id LIKE 'soundcloud^_exact^_%' ESCAPE '^' "
            "AND COALESCE(library_track_id_kind, 'lib2') <> 'server' ORDER BY id",
            (track_id,)).fetchall()
    except sqlite3.OperationalError:   # a catalogue without the matches table
        return None
    planned = path_identity(file_path)
    for row in rows:
        if not is_exact_id(row[0]):
            continue
        exact_id = str(row[0]).split('::', 1)[0]
        if ((row[1] and path_identity(row[1]) == planned)
                or carries_upload_id(file_path, sc_id_of(exact_id))):
            return exact_id
    return None


def _as_provider_album(album: Dict[str, Any], track_count: int,
                       total_discs: int) -> Dict[str, Any]:
    """Shape the catalogue album like the provider payload the context builder
    reads. Reusing that builder — rather than inventing a second context shape
    — is what keeps a reorganize destination identical to a download's."""
    secondary_types = album.get("secondary_types") or []
    if isinstance(secondary_types, str):
        try:
            decoded = json.loads(secondary_types)
        except (TypeError, ValueError):
            decoded = []
        secondary_types = decoded if isinstance(decoded, list) else []
    album_type = str(album.get("album_type") or "album").strip().lower() or "album"
    return {
        "id": album.get("spotify_id") or "",
        "name": album.get("title") or "Unknown Album",
        # the same date a download of this album files under, so a
        # reorganize never moves it to another [year] folder
        "release_date": album_release_date(album.get("release_date"), album.get("year")),
        "total_tracks": track_count,
        "total_discs": total_discs,
        "image_url": album.get("image_url") or "",
        "album_type": album_type,
        "record_type": album_type,
        "secondary_types": [str(value) for value in secondary_types if value],
        "is_compilation": album_type == "compilation",
        # #1299: the context builder hands this to the path builder, which
        # suffixes the folder exactly as the download did
        "disambiguation": str(album.get("disambiguation") or "").strip(),
        # the runtime the download filed it with ($albumtype's store rule)
        "duration_ms": int(album.get("duration_ms") or 0),
    }


def plan_album_reorganize(
    conn: Any,
    album_id: int,
    *,
    build_final_path_fn: Callable,
    transfer_dir: str,
    resolve_file_path_fn: Callable[[Optional[str]], Optional[str]],
) -> Dict[str, Any]:
    """Compute every track's destination for one lib2 album. Moves nothing.

    Returns the shape the reorganize preview and the rename executor both read,
    so what the user approves is exactly what runs.
    """
    from core.library_reorganize import (
        _build_album_info, _build_post_process_context, _canonical_file_path,
        _is_in_deleted_quarantine, _same_physical_file, _trim_to_transfer,
    )

    wants_quality = _templates_use_quality()
    # as at import, only a $media album template reads the formats; without it both keep #981
    wants_media = _templates_use("$media", "${media", keys=("album_path", "compilation_path"))
    media_by_edition: Dict[Any, List[str]] = {}
    album_row = _album_row(conn, album_id)
    if album_row is None:
        return {"success": False, "status": "no_album", "source": None,
                "album": "", "artist": "", "transfer_dir": transfer_dir,
                "tracks": []}

    album = _effective(conn, "release_group", album_row["id"], {
        "title": album_row["title"],
        "year": album_row["year"],
        "release_date": album_row["release_date"],
        "album_type": album_row["album_type"],
        "secondary_types": album_row["secondary_types"],
        "image_url": album_row["image_url"],
        # #2009: an explicit flag set by hand names the folder too
        "explicit": album_row["explicit"],
    })
    album["spotify_id"] = album_row["spotify_id"]
    # #2676: a release with no date in the catalogue (a single no provider
    # dated) planned its path with an empty $year, and a template's ($year)
    # dropped out of every name. its files' own tagged year stands in
    if not album.get("year") and not album_release_date(album.get("release_date"), None):
        tagged = _tagged_year(conn, album_id)
        if tagged:
            album["year"] = tagged
    album_title = album.get("title") or "Unknown Album"
    # ARCH-04: the same effective name the artist page shows, so a corrected
    # name reaches the folder on disk instead of only the UI.
    from core.library2.metadata_overrides import effective_artist_name
    artist_name = effective_artist_name(
        conn, album_row["primary_artist_id"], album_row["artist_name"]
    ) or "Unknown Artist"

    # 3.6.1 refused an album with placeholder metadata: a scan of untagged
    # files reads "Unknown Artist", and an old import titled the album with
    # its provider id. reorganizing either moves a hand-sorted folder into
    # "Unknown Artist/" or "Artist/1234567890/". say what to run instead.
    from core.library_reorganize import _is_unknown_artist
    _title = str(album_title or "").strip()
    if (_is_unknown_artist(album_row["artist_name"]) or _is_unknown_artist(artist_name)
            or (len(_title) >= 6 and _title.isdigit())):
        return {"success": False, "status": "placeholder_metadata",
                "source": None, "album": album_title, "artist": artist_name,
                "transfer_dir": transfer_dir, "tracks": [],
                "error": ("Album has placeholder metadata (Unknown Artist or numeric "
                          "title). Run the 'Fix Unknown Artists' repair job to recover "
                          "the real artist and album from the file tags before reorganize.")}

    all_rows = _track_rows(conn, album_id)
    from core.library2.retag import track_contexts
    references = {r['id']: r['db_data'] for r in track_contexts(conn, [r['id'] for r in all_rows])}
    # #2009: the track's explicit flag as the page shows it (a hand-set value
    # wins), so $explicit renders what the user sees; the raw column ignored it
    # an unbound track's reference blanks its disc; its own row still knows it
    all_tracks = [{**references[r['id']], 'id': r['id'], 'file_path': r['file_path'],
                   'file_id': r['file_id'],
                   'disc_number': (references[r['id']].get('disc_number')
                                   if references[r['id']].get('disc_number') is not None
                                   else r['disc_number']),
                   'explicit': _effective(conn, "track", r['id'], {"explicit": r['explicit']})["explicit"]}
                  for r in all_rows]
    tracks = [t for t in all_tracks if t["file_path"]]
    common = {
        "source": None,
        "album": album_title,
        "artist": artist_name,
        "transfer_dir": transfer_dir,
    }
    if not tracks:
        return {"success": False, "status": "no_tracks", **common, "tracks": []}

    # Same reasoning for the track count $albumtype splits on: it is the
    # RELEASE's, not how many of its files have arrived. Counting files
    # planned three downloaded tracks of a 12-track album into Single/,
    # where the download (which knew the release total) never put them.
    release_tracks = (album_row["expected_track_count"] or album_row["track_count"]
                      or len(all_tracks))

    # ARCH-03: the disc count is a property of the ALBUM, so it is read from
    # every catalogue position — including tracks whose file has not arrived
    # yet. Computing it after the file filter declared a known two-disc album
    # single-disc while only disc 1 was downloaded (`total_discs_declared=True`
    # suppresses the shared path builder's own disc detection), moved disc 1 out
    # of `Disc 1/`, and moved it straight back the moment disc 2's first file
    # landed — the #1080 oscillation from the other direction.
    total_discs = max((int(t.get('total_discs') or t['disc_number'] or 1) for t in all_tracks), default=1)
    filing = _filing(album_row, album)
    album["disambiguation"] = (filing["disambiguation"] if filing["disambiguation"] is not None
                               else _tagged_disambiguation(tracks, resolve_file_path_fn))

    planned: List[Dict[str, Any]] = []
    for track in tracks:
        db_path = track["file_path"]
        resolved = resolve_file_path_fn(db_path) if db_path else None
        file_ext = os.path.splitext(resolved or db_path or ".flac")[1] or ".flac"
        title = track.get("title") or ""
        item = {
            "track_id": track["id"],
            "file_id": track["file_id"],
            "source_db_path": db_path,
            "sibling_files": [],
            "title": title,
            "track_number": track.get("track_number") or 0,
            "disc_number": int(track.get("disc_number") or 1),
            "current_path": _trim_to_transfer(db_path, resolved, transfer_dir),
            "new_path": "",
            "current_path_abs": resolved or "",
            "new_path_abs": "",
            "file_exists": resolved is not None,
            "unchanged": False,
            "collision": False,
            "matched": resolved is not None,
            "reason": None if resolved else "File not found on disk",
        }

        # #746: files parked in the duplicate-cleaner quarantine
        # (<transfer>/deleted) are not library files and must stay put.
        if resolved and _is_in_deleted_quarantine(resolved, transfer_dir):
            item["matched"] = False
            item["reason"] = "In deleted/quarantine folder — skipped"
            planned.append(item)
            continue
        if not item["matched"]:
            planned.append(item)
            continue
        if track.get('edition_status') == 'unknown' and conn.execute(
                "SELECT COUNT(DISTINCT release_edition_id) FROM lib2_release_tracks WHERE track_id=?",
                (track['id'],)).fetchone()[0] > 1:
            # two editions put this recording at different slots: a real
            # choice for the user, never a guess (a track bound to no edition
            # at all is also 'unknown': that one is placed by its title below)
            item.update(matched=False, reason='Two editions place this track at different '
                                              'positions; select the release edition in Re-identify')
            planned.append(item)
            continue
        if not track.get('track_number'):
            # no number (a 3.6.1 row that had none, kept as 0): 3.6.1 matched
            # the title against the release's tracklist and fell back to 1, and
            # moved the file. same here, from the album's own editions
            # review 4 R4-B-1: a track bound to no edition comes here with its
            # number blanked, though its own row holds one (a bonus track
            # stored as #7). that number first; the title, then 1, only
            # when the row has none
            own = conn.execute("SELECT track_number, disc_number FROM lib2_tracks WHERE id=?",
                               (track['id'],)).fetchone()
            position = ((int(own[0]), int(own[1] or 1)) if own and own[0] and int(own[0]) > 0
                        else _position_by_title(conn, album_id, title))
            track = {**track, 'track_number': position[0] if position else 1,
                     'disc_number': (position[1] if position else track.get('disc_number')) or 1}
            item.update(track_number=track['track_number'], disc_number=int(track['disc_number']))

        # A matching basename is not evidence that neighbouring audio belongs
        # to this recording. Carry only catalogue versions of this track in
        # the selected source directory, and retain their IDs for the updater.
        from core.library2.sql_util import owner_clause
        from core.library_reorganize import _AUDIO_EXTS
        source_dir = _canonical_file_path(os.path.dirname(resolved))
        source_stem = os.path.splitext(os.path.basename(resolved))[0]
        for sibling in conn.execute(
            f"""SELECT f.id, f.path FROM lib2_track_files f
                 WHERE f.track_id=? AND f.id<>?
                   AND COALESCE(f.file_state,'active') NOT IN ('missing_confirmed','deleted')
                   {owner_clause(column='f.owner_profile_id')}""",
            (track['id'], track['file_id']),
        ):
            sibling_abs = resolve_file_path_fn(sibling['path']) if sibling['path'] else None
            if not sibling_abs or _same_physical_file(sibling_abs, resolved):
                continue
            stem, ext = os.path.splitext(os.path.basename(sibling_abs))
            if (stem == source_stem and ext.lower() in _AUDIO_EXTS
                    and _canonical_file_path(os.path.dirname(sibling_abs)) == source_dir):
                item['sibling_files'].append({
                    'file_id': sibling['id'], 'source_db_path': sibling['path'],
                    'current_path_abs': sibling_abs,
                })
        # 3.6.1's lossy copy kept the lossless file beside the copy it made,
        # and an upgraded library often catalogued only one of them: the other
        # stayed behind in the old folder and the folder never emptied. Only
        # a pair the lossy-copy setting itself explains is carried; any other
        # same-named audio is someone else's recording and stays put.
        item['sibling_files'].extend(
            _uncatalogued_lossy_twins(conn, resolved, item['sibling_files'],
                                      resolve_file_path_fn))

        artists = _track_performers(conn, track["id"], artist_name) or [artist_name]
        # $media: the catalogue's formats, else the file's MEDIA tag
        media = (_edition_media(conn, album_id, track.get("edition_id"), media_by_edition)
                 if wants_media else [])
        media_tag = (_tagged_media(resolved)
                     if not media and wants_media and os.path.isfile(resolved) else "")
        context = _build_post_process_context(
            _as_provider_album({**album, "title": track['album_title'], "album_type": filing["type"],
                                "duration_ms": filing.get("duration_ms") or 0},
                               filing["total_tracks"] or release_tracks, total_discs),
            {
                "id": "",
                "name": title,
                "track_number": track.get("track_number") or 1,
                "disc_number": int(track.get("disc_number") or 1),
                "duration_ms": 0,
                "artists": [{"name": a} for a in artists],
            },
            artist_name,
            track['album_title'],
            total_discs,
            local_title=title,
            local_year=(str(album["year"]) if album.get("year") else None),
            # #1859/#1860: the same $explicit / $contentrating and the artist's
            # mbid for $albumartistinfo a download filed it with, so a
            # reorganize never strips [E] off a folder the next download adds
            local_explicit=_flag(track.get("explicit")),
            local_album_explicit=_flag(album.get("explicit")),
            local_artist_mbid=(album_row["artist_musicbrainz_id"] or None),
            media=media,
            media_tag=media_tag,
            record_type=filing["type"],
            type_source=filing["source"],
        )
        # a file the library already has keeps the library folder it is in
        # (#2332, core/library_rules.py): reorganize renames inside it and
        # never moves an album to another library by a name lookup
        context["_library_current_path"] = resolved or ""
        context["_library_album_id"] = int(album_id)
        exact_id = _exact_upload_id(conn, track["id"], db_path)
        if exact_id:
            # an exact soundcloud upload's file: its import filed it with its
            # id on the name (imports/paths.exact_upload_path) beside the
            # original's file; the plan keeps it there, as the import's track
            # info did
            context["track_info"]["id"] = exact_id
        if wants_quality and resolved and os.path.isfile(resolved):
            # #2195: $quality comes from the file itself, as a download fills
            # it. the planner never set it, so a rename dropped it from the
            # name. read only when a template uses it: it opens every file
            from core.imports.file_ops import get_audio_quality_string
            context["_audio_quality"] = get_audio_quality_string(resolved)
        if filing["locked"] is not None:
            # reproduce the download's decision exactly: its source and its
            # lock, not the context builder's own guess from the source name
            context["_album_type_source"] = filing["source"]
            context["spotify_album"]["album_type_locked"] = filing["locked"]
        try:
            new_full, _ok = build_final_path_fn(
                context, context["spotify_artist"], _build_album_info(context),
                file_ext, create_dirs=False,
            )
            item["new_path_abs"] = new_full or ""
            item["new_path"] = (
                os.path.relpath(new_full, transfer_dir)
                if transfer_dir and new_full and new_full.startswith(transfer_dir)
                else new_full or ""
            )
            if resolved and new_full and _same_physical_file(resolved, new_full):
                item["unchanged"] = True
        except Exception as exc:  # noqa: BLE001 - reported per track, never fatal
            item["reason"] = f"Couldn't compute destination path: {exc}"
        planned.append(item)

    # Two tracks planned onto one path would overwrite each other on apply:
    # post-processing publishes through `safe_move_file`, an atomic
    # `os.replace` that never refuses an occupied destination.
    #
    # An `unchanged` track is one already sitting at its destination. It does
    # not move, but it is still the file another track would land on top of —
    # so it takes part in the detection as an occupant while never being
    # flagged itself. Skipping unchanged rows outright (as this did) left the
    # single most destructive shape invisible: a second track silently
    # replacing a file the plan reported as needing no work at all.
    seen: Dict[str, Dict[str, Any]] = {}
    for item in planned:
        if not item["matched"] or not item["new_path"]:
            continue
        key = _canonical_file_path(item.get("new_path_abs") or item["new_path"])
        first = seen.get(key)
        if first is None:
            seen[key] = item
            continue
        for clashing in (first, item):
            if not clashing["unchanged"]:
                clashing["collision"] = True

    return {"success": True, "status": "planned", **common, "tracks": planned}


__all__ = ["plan_album_reorganize"]
