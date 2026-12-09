"""Persist Library-v2 file-tag snapshots using the existing tag reader."""

from __future__ import annotations

import json
import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, Optional

from utils.logging_config import get_logger

from .status import EXPECTED_TAGS

logger = get_logger("library2.tag_cache")


def _present(value: Any) -> bool:
    return value not in (None, "", [], {}, False)


def normalized_tag_snapshot(file_tags: Dict[str, Any]) -> Dict[str, Any]:
    """Map ``core.tag_writer.read_file_tags`` output to the UI cache shape."""
    res = {
        "title": file_tags.get("title"),
        "artist": file_tags.get("artist"),
        "album": file_tags.get("album"),
        "albumartist": file_tags.get("album_artist"),
        "track_number": file_tags.get("track_number"),
        "disc_number": file_tags.get("disc_number"),
        "year": file_tags.get("year"),
        "genre": file_tags.get("genre"),
        "cover": bool(file_tags.get("has_cover_art")),
        "total_tracks": file_tags.get("total_tracks"),
        "total_discs": file_tags.get("total_discs"),
        "cover_sidecar": file_tags.get("cover_sidecar"),
        "original_date": file_tags.get("original_date"),
    }
    for k in (
        "duration_ms",
        "lyrics",
        "replaygain_track_gain",
        "replaygain_track_peak",
        "replaygain_album_gain",
        "replaygain_album_peak",
    ):
        if file_tags.get(k) is not None:
            res[k] = file_tags[k]
    # what a re-tag writes and its verifier reads back (#2381): without them
    # in the snapshot an isrc, bpm or source id finding never closed
    for k in ("isrc", "bpm"):
        if file_tags.get(k) not in (None, ""):
            res[k] = file_tags[k]
    # the provider ids, always, {} when the file has none: MBID Mismatch and
    # Album Tag Consistency read them here instead of opening the file, and
    # a snapshot without the key is one stored before it was kept
    ids = file_tags.get("source_ids")
    res["source_ids"] = ({str(k): v for k, v in ids.items() if v not in (None, "")}
                         if isinstance(ids, dict) else {})
    return res


def persist_tag_cache(conn, file_id: int, file_tags: Dict[str, Any], config_manager=None, *, source='scan') -> bool:
    """Persist a successful read, or invalidate stale cache on read failure.

    JSON ``null`` is the explicit unknown sentinel for list caches. It makes
    ``compute_metadata_gaps`` fall back to DB knowledge rather than treating an
    unreadable file as either gap-free or as its previous stale snapshot.
    """
    return persist_tag_cache_changed(conn, file_id, file_tags, config_manager, source=source)[0]


def _same_snapshot(stored_json: Any, snapshot: Dict[str, Any]) -> bool:
    from core.library2.validation import same_validation
    try:
        stored = json.loads(stored_json or "{}")
    except (TypeError, ValueError):
        return False
    # through json both ways: tuples, int keys and the like compare as stored
    return same_validation(stored, json.loads(json.dumps(snapshot, sort_keys=True)))


def _same_list(stored_json: Any, value: Any) -> bool:
    try:
        return json.loads(stored_json) == value
    except (TypeError, ValueError):
        return False


def persist_tag_cache_changed(conn, file_id: int, file_tags: Dict[str, Any], config_manager=None, *,
                              source='scan'):
    """``persist_tag_cache``, returning ``(read ok, anything written)``.

    reads come first and a row is only written when it changes: a rescan of a
    file nobody touched takes no write lock (an UPDATE that changes nothing
    still takes it, and holds it to the commit)."""
    stored = conn.execute(
        "SELECT tags_json, missing_tags_json, metadata_gaps_json FROM lib2_track_files WHERE id=?",
        (int(file_id),)).fetchone()
    if file_tags.get("error"):
        if stored is not None and (stored[0], stored[1], stored[2]) == ("{}", "null", "null"):
            return False, False
        conn.execute(
            """UPDATE lib2_track_files
                  SET tags_json='{}', missing_tags_json='null',
                      metadata_gaps_json='null', updated_at=CURRENT_TIMESTAMP
                WHERE id=?""",
            (int(file_id),),
        )
        return False, True

    snapshot = normalized_tag_snapshot(file_tags)
    from core.library2.validation import validate_tags, persist_validation, warm_finding_links
    from core.metadata.common import get_config_manager
    config_manager = config_manager or get_config_manager()
    # before the first write: built later it would run with the lock held
    warm_finding_links(conn)
    # first, so the check below reads the healed title (#2549)
    healed = heal_version_title(conn, int(file_id), file_tags.get("title"))
    validation = validate_tags(conn, file_id, file_tags, config_manager)
    validation['source'] = source
    file_tags['_validation'] = validation
    snapshot['_validation'] = validation
    missing = [tag for tag in EXPECTED_TAGS if not _present(snapshot.get(tag))
               and (tag != 'cover' or config_manager.get('metadata_enhancement.embed_album_art', True))]
    gaps = list(dict.fromkeys(missing + [k for k, v in validation['checks'].items() if v in ('missing', 'mismatch')]))
    changed = healed
    if stored is None or not (_same_snapshot(stored[0], snapshot) and _same_list(stored[1], missing)
                              and _same_list(stored[2], gaps)):
        conn.execute(
            """UPDATE lib2_track_files
                  SET tags_json=?, missing_tags_json=?, metadata_gaps_json=?,
                      updated_at=CURRENT_TIMESTAMP
                WHERE id=?""",
            (
                json.dumps(snapshot, sort_keys=True),
                json.dumps(missing),
                json.dumps(gaps),
                int(file_id),
            ),
        )
        changed = True
    # a compilation track credited to "Various Artists" alone (A05)
    from core.library2.compilation_credits import heal_compilation_credit
    changed |= bool(heal_compilation_credit(conn, int(file_id), file_tags))
    before = getattr(conn, "total_changes", None)
    persist_validation(conn, file_id, validation)
    changed |= before is None or conn.total_changes != before
    changed |= adopt_file_bpm(conn, int(file_id), file_tags.get("bpm"))
    changed |= adopt_file_isrc(conn, int(file_id), file_tags.get("isrc"))
    return True, changed


def plausible_bpm(value: Any) -> Optional[float]:
    """a tempo worth keeping, or None (0, junk text, 9999 from a broken tagger)"""
    try:
        bpm = float(value)
    except (TypeError, ValueError):
        return None
    return bpm if math.isfinite(bpm) and 20 <= bpm <= 400 else None


def adopt_file_bpm(conn, file_id: int, value: Any) -> bool:
    """The library takes a track's bpm from its file when it has none (#1939).

    a re-tag that pulled beatport's bpm into the file, a file tagged elsewhere:
    the tempo sat in the file and the library showed nothing. only ever fills
    an empty bpm from the track's primary file, so a backfilled or hand-set
    value is never replaced by a tag."""
    bpm = plausible_bpm(value)
    if bpm is None:
        return False
    held = conn.execute(
        """SELECT t.bpm FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id=t.id
            WHERE f.id=? AND f.is_primary=1""", (int(file_id),)).fetchone()
    if held is None or held[0]:
        return False  # read first: a no-op update still takes the write lock
    cur = conn.execute(
        """UPDATE lib2_tracks SET bpm=?, updated_at=CURRENT_TIMESTAMP
            WHERE id=(SELECT track_id FROM lib2_track_files WHERE id=? AND is_primary=1)
              AND (bpm IS NULL OR bpm=0)""",
        (round(bpm, 1), int(file_id)),
    )
    return cur.rowcount > 0


_ISRC_SHAPE = re.compile(r"[A-Z]{2}[A-Z0-9]{3}[0-9]{7}")


def plausible_isrc(value: Any) -> Optional[str]:
    """an isrc worth keeping, upper-cased, or None ("n/a", a url, a catalogue
    number). hyphenated and spaced forms ("US-RC1-76-07839") are accepted."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if isinstance(value, bytes):
        value = value.decode("utf-8", "ignore")
    text = re.sub(r"[\s-]", "", str(value or "")).upper()
    return text if _ISRC_SHAPE.fullmatch(text) else None


def adopt_track_isrc(conn, track_id: int, value: Any) -> bool:
    """the library takes a track's isrc from its file when it has none (#1921).

    the standalone full refresh and simple downloads identify a file from its
    own tags, and its isrc was the one tag left behind. only ever fills an
    empty isrc, so a provider's or a hand-set one is never replaced."""
    isrc = plausible_isrc(value)
    if isrc is None:
        return False
    held = conn.execute("SELECT NULLIF(TRIM(isrc), '') FROM lib2_tracks WHERE id=?",
                        (int(track_id),)).fetchone()
    if held is None or held[0] is not None:
        return False  # read first: a no-op update still takes the write lock
    cur = conn.execute(
        "UPDATE lib2_tracks SET isrc=?, updated_at=CURRENT_TIMESTAMP"
        " WHERE id=? AND NULLIF(TRIM(isrc), '') IS NULL",
        (isrc, int(track_id)),
    )
    return cur.rowcount > 0


def heal_version_title(conn, file_id: int, file_title: Any) -> bool:
    """the library takes its file's title back when the only difference is
    the file's version qualifier: a Full Retag had renamed "Song
    (Instrumental)" to the provider's "Song", and the Wanted row for the
    instrumental never cleared, owned matches on the title (#2549).

    only the track's one file (or its primary) speaks for it, and a title the
    user set by hand or a locked album stays."""
    from core.library2.version_words import drops_version_qualifier
    row = conn.execute(
        "SELECT t.id, t.title FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id"
        " WHERE f.id=? AND COALESCE(f.file_state,'active')='active'"
        "   AND (f.is_primary=1 OR NOT EXISTS (SELECT 1 FROM lib2_track_files o"
        "        WHERE o.track_id=f.track_id AND o.id<>f.id"
        "          AND COALESCE(o.file_state,'active')='active'))",
        (int(file_id),)).fetchone()
    if row is None or not drops_version_qualifier(file_title, row[1]):
        return False
    try:
        from core.library2.metadata_overrides import get_field_overrides
        if 'title' in get_field_overrides(conn, entity_type='track', entity_id=int(row[0])):
            return False
    except Exception as exc:  # noqa: BLE001 - no override table: nothing hand-set
        logger.debug("override lookup for track %s: %s", row[0], exc)
    try:
        from core.library2 import locks
        if locks.blocks_entity('track', row[0], 'metadata', 'Version title heal', conn=conn):
            return False
    except Exception:  # noqa: BLE001 - unsure about a lock: leave the title
        return False
    cur = conn.execute(
        "UPDATE lib2_tracks SET title=?, updated_at=CURRENT_TIMESTAMP WHERE id=? AND title=?",
        (str(file_title).strip(), int(row[0]), row[1]))
    if cur.rowcount:
        logger.info("track %s takes its file's title back: %r -> %r", row[0], row[1], file_title)
    return cur.rowcount > 0


def adopt_file_isrc(conn, file_id: int, value: Any) -> bool:
    """adopt_track_isrc, for the track whose primary file this is"""
    row = conn.execute(
        "SELECT track_id FROM lib2_track_files WHERE id=? AND is_primary=1",
        (int(file_id),),
    ).fetchone()
    return bool(row) and adopt_track_isrc(conn, row[0], value)


def read_tag_snapshot(path: str) -> Dict[str, Any]:
    """Read tags through the canonical engine without holding a DB handle."""
    from core.tag_writer import read_file_tags

    try:
        tags = read_file_tags(path)
        from core.metadata.art_apply import folder_has_cover_sidecar
        import os
        tags['cover_sidecar'] = folder_has_cover_sidecar(os.path.dirname(path))
        return tags
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc) or exc.__class__.__name__}


def read_and_persist_tag_cache(conn, file_id: int, path: str) -> bool:
    """Read through the canonical tag engine and persist its snapshot."""
    return persist_tag_cache(conn, file_id, read_tag_snapshot(path))


def fetch_tag_snapshot(conn, file_id: int, path: str) -> bool:
    """the scoped fetch a healer asks for when a file was never read: its
    library path resolved, read through the canonical engine, stored. does
    not commit."""
    from core.library2.paths import resolve_lib2_path
    resolved = resolve_lib2_path(path) or path
    return persist_tag_cache(conn, int(file_id), read_tag_snapshot(resolved))


def stored_snapshot(conn, file_id: int, path: Any, tags_json: Any = None, *,
                    missing_tags_json: Any = None, need: Optional[str] = None,
                    budget: Optional[list] = None) -> Dict[str, Any]:
    """a file's stored tag snapshot, the way a healer reads a file's word.
    Read once through ``fetch_tag_snapshot`` when the file was never read,
    or (``need``) when the snapshot was stored before it kept that key
    ("source_ids"), while ``budget`` (a one-item list the caller's run counts
    down) lasts. ``{}`` for a file nothing could read. Does not commit."""
    from core.library2.status import _coerce_tags
    snapshot = _coerce_tags(tags_json)
    stale = (not snapshot and never_read(path, True, missing_tags_json)) or (
        need is not None and bool(snapshot) and need not in snapshot)
    if not stale or not path or (budget is not None and budget[0] <= 0):
        return snapshot
    if budget is not None:
        budget[0] -= 1
    try:
        fetch_tag_snapshot(conn, int(file_id), str(path))
        row = conn.execute("SELECT tags_json FROM lib2_track_files WHERE id=?", (int(file_id),)).fetchone()
        return _coerce_tags(row[0] if row else None)
    except Exception as exc:  # noqa: BLE001 - an unreadable file says nothing
        logger.debug("snapshot of %s not read: %s", path, exc)
        return {}


def album_artist_value(value: Any) -> str:
    """the album artist a snapshot holds: a string, or a list's first entry
    (``json_extract`` hands a list back as its json text)"""
    if isinstance(value, str) and value.startswith("["):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    if isinstance(value, list):
        value = value[0] if value else ""
    return str(value or "").strip()


def stored_album_artist(conn, file_id: int) -> str:
    """the album artist this file's stored snapshot names, '' for none"""
    row = conn.execute(
        "SELECT CASE WHEN json_valid(tags_json) THEN json_extract(tags_json, '$.albumartist') END"
        " FROM lib2_track_files WHERE id=?", (int(file_id),)).fetchone()
    return album_artist_value(row[0] if row else None)


def never_read(path: Any, blank: Any, missing_tags_json: Any) -> bool:
    """the tag reader never read this file: ``metadata_scan_status``'s own
    rule (an empty snapshot that is not a failed read), from the columns
    alone, so a caller need not select a snapshot that may hold lyrics"""
    from core.library2.status import metadata_scan_status
    return metadata_scan_status({"path": path, "tags_json": "{}" if blank else "read",
                                 "missing_tags_json": missing_tags_json}) == "pending"


def album_artist_of(conn, path: str, *, fetch: bool = True) -> str:
    """the album artist the library's stored snapshot of this file names.
    a file never read is read once first (``fetch_tag_snapshot``), so a
    detection that needs a file's word reads it from the catalogue. '' when
    nothing names one or the file is not the library's. does not commit."""
    row = conn.execute(
        "SELECT id, TRIM(COALESCE(tags_json, '')) IN ('', '{}'), missing_tags_json"
        " FROM lib2_track_files WHERE path=? AND COALESCE(file_state, 'active')='active'"
        " ORDER BY id LIMIT 1", (path,)).fetchone()
    if row is None:
        return ""
    if fetch and never_read(path, row[1], row[2]):
        try:
            fetch_tag_snapshot(conn, int(row[0]), path)
        except Exception as exc:  # noqa: BLE001 - an unreadable file names nobody
            logger.debug("snapshot of %s not read: %s", path, exc)
            return ""
    return stored_album_artist(conn, int(row[0]))


def observe_file_tags(database, file_id, path, config, source):
    """Tools share the reader and persist before notifying either view."""
    from contextlib import closing
    from core.library2.validation import notify_changes
    tags = read_tag_snapshot(path)
    with closing(database._get_connection()) as conn, conn:
        persist_tag_cache(conn, file_id, tags, config, source=source)
    notify_changes([file_id])
    return tags


def _precache_max_workers(config_manager, default: int = 3) -> int:
    """Shared pool-size knob with ``core.auto_import_worker``/the artwork and
    tracklist precache stages — same config key, same default."""
    if config_manager is None:
        return default
    try:
        return max(1, int(config_manager.get("auto_import.max_workers", default)))
    except Exception:  # noqa: BLE001
        return default


def precache_tag_cache(database, config_manager, *, progress=None) -> Dict[str, int]:
    """Populate ``tags_json`` (has_replaygain/has_lyrics/etc.) for files the
    importer just seeded but never read.

    The importer only knows format/bitrate/size from the legacy DB (see
    ``core.library2.importer``) — it never opens a file, so ``tags_json``
    stays at its schema default ``'{}'`` and has_replaygain/has_lyrics read
    as False until a manual "Refresh & Scan" (``core.library2.scan.rescan_files``)
    probes them. This runs that same tag read right after import, bounded by
    a ``ThreadPoolExecutor`` (same pattern/config key as
    ``precache_all_artwork``/``precache_tracklists``) so a library of
    thousands of tracks doesn't block import on a serial file-by-file loop.
    Only never-scanned files (``tags_json`` still at its default) are
    touched, so re-running after a real scan is a no-op.
    """
    from core.library2.paths import resolve_lib2_path

    counts = {"scanned": 0, "updated": 0}
    try:
        conn = database._get_connection()
    except Exception:  # noqa: BLE001
        return counts
    try:
        rows = conn.execute(
            "SELECT id, path FROM lib2_track_files "
            "WHERE path IS NOT NULL AND path <> '' AND tags_json = '{}'"
        ).fetchall()
    except Exception as e:  # noqa: BLE001
        logger.debug("tag cache precache query failed: %s", e)
        return counts
    finally:
        conn.close()

    pending = [(int(r["id"]), r["path"]) for r in rows]
    total = len(pending)
    progress_lock = threading.Lock()
    done = [0]
    if progress:
        progress("tags", 0, total)

    def _read_one(file_id: int, raw_path: str) -> bool:
        path = resolve_lib2_path(raw_path)
        if not path:
            return False
        try:
            thread_conn = database._get_connection()
        except Exception:  # noqa: BLE001
            return False
        try:
            updated = persist_tag_cache(thread_conn, file_id, read_tag_snapshot(path), config_manager, source='precache')
            thread_conn.commit()
            from core.library2.validation import notify_changes
            notify_changes([file_id])
            return updated
        except Exception as e:  # noqa: BLE001
            logger.debug("tag cache precache read failed (%s): %s", file_id, e)
            return False
        finally:
            thread_conn.close()

    try:
        if pending:
            max_workers = _precache_max_workers(config_manager)
            with ThreadPoolExecutor(
                max_workers=max_workers, thread_name_prefix="Lib2TagCache"
            ) as executor:
                futures = {
                    executor.submit(_read_one, fid, p): fid for fid, p in pending
                }
                for future in as_completed(futures):
                    counts["scanned"] += 1
                    if future.result():
                        counts["updated"] += 1
                    with progress_lock:
                        done[0] += 1
                        if progress and (done[0] % 50 == 0 or done[0] == total):
                            progress("tags", done[0], total)
    except Exception as e:  # noqa: BLE001
        logger.debug("tag cache precache error: %s", e)
    if progress:
        progress("tags", total, total)
    logger.info("Library tag-cache precache: %s", counts)
    return counts


__all__ = [
    "normalized_tag_snapshot",
    "persist_tag_cache",
    "precache_tag_cache",
    "read_and_persist_tag_cache",
    "read_tag_snapshot",
]
