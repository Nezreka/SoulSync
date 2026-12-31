"""Reconcile ``lib2_track_files.path`` rows that drifted away from disk.

pathdrift25-01 / LV2-017: ``resolve_lib2_path`` only compensates root and
mount differences.  A *filename* that changed underneath the catalogue — the
classic case being a disc-prefix template change, ``01-01 - Title.flac`` on
the row versus ``01 - Title.flac`` on disk — resolves to ``None``, and every
consumer then treats a physically present file as absent:

* ``rescan_files`` never reaches ``persist_tag_cache``, so the track's
  metadata scan stays ``pending`` forever, no matter how often the user runs
  "Refresh & Scan";
* the parent directory *does* exist, so ``missing_path_root_is_healthy`` calls
  the miss credible and two scans later the row is ``missing_confirmed`` —
  wanted/redownload logic can then go looking for a song that is right there.

LV2-017's correction contract promised a read-only backfill for installations
that drifted *before* the forward fix (H-13) landed.  This module is that
tool. Its repair job is deliberately review-only. During an exclusive legacy
upgrade, however, the same conservative matcher automatically applies its one
unambiguous, reverified proposal so existing users need no cleanup click.
Ambiguous matches are never guessed — pointing a catalogue row at the wrong
file is far worse than leaving it unresolved.

Nothing here mutates the filesystem.  The only write is
:func:`apply_path_drift_fix`, which re-verifies every precondition and then
updates the stored native index path.
"""

from __future__ import annotations

import json
import os
from contextlib import closing
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

# Imported as a MODULE, not as two names: `from ... import resolve_lib2_path`
# captures whatever the attribute happens to be at first import. This module is
# imported lazily from the scan, so in a test suite the first import can land
# inside a test that has the resolver patched — and that stand-in then stays
# bound here for the rest of the session, making unrelated tests fail depending
# on their order. Going through the module re-reads the attribute every call.
from core.library2 import paths as _paths
from core.quality.source_map import AUDIO_EXTENSIONS
from utils.logging_config import get_logger

logger = get_logger("library2.path_drift")

# Bounded by default: this walks directories for rows the resolver already
# failed on, and an operator wants a reviewable list, not a full-library dump.
DEFAULT_LIMIT = 500


@dataclass(frozen=True)
class DriftMatch:
    """One directory's answer for a single drifted filename."""

    status: str  # 'proposed' | 'ambiguous' | 'no_candidate'
    basename: Optional[str] = None
    reason: str = ""
    alternatives: Tuple[str, ...] = field(default_factory=tuple)


def split_track_numbering(stem: str) -> Tuple[Optional[int], str]:
    """Peel a leading ``disc-track``/``track`` prefix off a filename stem.

    Returns ``(track_number, remainder)``; the track number is the *last*
    number of the prefix, which is what both ``01-01 - Title`` (disc 1,
    track 1) and ``01 - Title`` mean.
    """
    rest = stem.lstrip()
    numbers: List[int] = []
    while True:
        digits = ""
        idx = 0
        while idx < len(rest) and rest[idx].isdigit() and len(digits) < 3:
            digits += rest[idx]
            idx += 1
        if not digits:
            break
        after = rest[idx:]
        stripped = after.lstrip()
        # A number only counts as numbering when a separator or space follows
        # it, so "1nonly - Song" keeps its whole stem.  "99 Problems" is
        # genuinely ambiguous and does get peeled; the track-number check in
        # the matcher is what keeps that from pairing two different songs.
        if stripped[:1] in ("-", ".", "_") or (after and after[:1] == " "):
            separator = stripped[:1] if stripped[:1] in ("-", ".", "_") else ""
            remainder = stripped[1:] if separator else stripped
            if not remainder.strip():
                break
            numbers.append(int(digits))
            rest = remainder.lstrip()
            continue
        break
    if not numbers:
        return None, stem.strip()
    return numbers[-1], rest.strip()


def _title_key(text: str) -> str:
    """Case-folded, punctuation-free, Unicode-preserving comparison key."""
    return "".join(ch for ch in str(text or "").casefold() if ch.isalnum())


def _describe(name: str) -> Tuple[str, Optional[int], str]:
    """``(extension, track_number, title_key)`` for one filename."""
    stem, ext = os.path.splitext(os.path.basename(str(name or "")))
    number, remainder = split_track_numbering(stem)
    return ext.lower(), number, _title_key(remainder)


def match_drifted_filename(
    stored_name: str,
    listing: Sequence[str],
    *,
    expected_size: Optional[int] = None,
    size_of: Optional[Callable[[str], Optional[int]]] = None,
    converted: bool = False,
) -> DriftMatch:
    """Pick the one file in ``listing`` that is plausibly ``stored_name``.

    Precision over recall by design.  A candidate qualifies only when it is
    the same audio container and its title key matches after the leading
    track numbering is peeled off; a *different* track number disqualifies it
    unless the file size confirms the pairing (same title on two real tracks
    is common, and stealing one for the other is exactly the failure this tool
    must not create).  Several qualifying candidates are reported as
    ``ambiguous`` unless the expected size singles one out.
    """
    want_ext, want_number, want_title = _describe(stored_name)
    if not want_title or want_ext not in AUDIO_EXTENSIONS:
        return DriftMatch(status="no_candidate", reason="unusable stored filename")

    qualified: List[str] = []
    size_matched: List[str] = []
    for name in listing:
        if os.path.basename(name) == os.path.basename(stored_name):
            continue  # the stored name itself is not a fix
        ext, number, title = _describe(name)
        if ext != want_ext or title != want_title:
            continue
        same_size = False
        if expected_size is not None and size_of is not None:
            try:
                same_size = int(expected_size) == int(size_of(name) or -1)
            except (TypeError, ValueError):
                same_size = False
        numbering_ok = want_number is None or number is None or number == want_number
        if not numbering_ok and not same_size:
            continue
        qualified.append(os.path.basename(name))
        if same_size:
            size_matched.append(os.path.basename(name))

    if not qualified and converted:
        # converted in place: 'Song.flac' gone, 'Song.opus' there under the
        # very same name (#2864, people who keep a lossy copy to save room).
        # only the exact name in another audio format, and only one of them:
        # 'Song.opus' and 'Song.mp3' both there is left for a person to pick.
        # only for a caller that checks no other row owns it: SoulSync's own
        # lossy copy sits beside its FLAC as a row of its own, never this one
        want_stem = os.path.splitext(os.path.basename(stored_name))[0].casefold()
        copies = sorted(
            os.path.basename(name) for name in listing
            if os.path.splitext(os.path.basename(name))[0].casefold() == want_stem
            and os.path.splitext(name)[1].lower() in AUDIO_EXTENSIONS
            and os.path.splitext(name)[1].lower() != want_ext)
        if len(copies) == 1:
            return DriftMatch(status="proposed", basename=copies[0],
                              reason="same name, converted")
        if len(copies) > 1:
            return DriftMatch(status="ambiguous", reason="several converted copies",
                              alternatives=tuple(copies))
    if not qualified:
        return DriftMatch(status="no_candidate", reason="no plausible file in directory")
    if len(qualified) == 1:
        return DriftMatch(status="proposed", basename=qualified[0], reason="title match")
    if len(size_matched) == 1:
        return DriftMatch(status="proposed", basename=size_matched[0],
                          reason="title and size match")
    return DriftMatch(status="ambiguous", reason="several plausible files",
                      alternatives=tuple(sorted(qualified)))


def has_drift_candidate(
    stored_path: Any,
    *,
    expected_size: Optional[int] = None,
    config_manager: Any = None,
) -> bool:
    """Whether an unresolvable path plausibly drifted instead of vanishing.

    Used by the scan to keep such a row out of the ``missing_confirmed``
    lifecycle: the directory is there and still holds a file that looks like
    this row's, so declaring the file gone (and letting wanted/redownload act
    on that) would be wrong while the reconcile proposal is still pending.
    Ambiguous directories count too — "probably one of these two" is still not
    "deleted".  Never raises.
    """
    try:
        stored = str(stored_path or "")
        if not stored:
            return False
        directory = _paths.resolve_lib2_directory(stored, config_manager)
        if not directory:
            return False
        match = match_drifted_filename(
            os.path.basename(stored.replace("\\", "/")),
            _listing(directory),
            expected_size=expected_size,
            size_of=lambda name: (
                os.path.getsize(os.path.join(directory, name))
                if os.path.exists(os.path.join(directory, name)) else None
            ),
        )
        return match.status in ("proposed", "ambiguous")
    except Exception as exc:  # noqa: BLE001
        logger.debug("drift candidate probe failed (%s): %s", stored_path, exc)
        return False


def _stored_sibling(stored_path: str, basename: str) -> str:
    """Rebuild a stored-namespace path with a different filename.

    The catalogue keeps paths in the *media server's* namespace; writing the
    locally resolved path back would silently re-namespace the row.  Only the
    filename drifted, so only the filename is replaced — separator included.
    """
    separator = "\\" if "\\" in stored_path and "/" not in stored_path else "/"
    head = stored_path.rsplit(separator, 1)[0] if separator in stored_path else ""
    return f"{head}{separator}{basename}" if head else basename


def _listing(directory: str) -> List[str]:
    try:
        with os.scandir(directory) as entries:
            return [entry.name for entry in entries if entry.is_file()]
    except OSError as exc:
        logger.debug("path drift listing failed (%s): %s", directory, exc)
        return []


def _claimed_by_other_row(conn, file_id: int, stored_candidate: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM lib2_track_files WHERE path=? AND id<>? "
        "  AND COALESCE(file_state,'active')<>'deleted' LIMIT 1",
        (stored_candidate, int(file_id)),
    ).fetchone()
    return row is not None


def scan_path_drift(
    database,
    *,
    file_ids: Optional[List[int]] = None,
    limit: int = DEFAULT_LIMIT,
    config_manager: Any = None,
) -> Dict[str, Any]:
    """Read-only report of index rows whose stored path no longer resolves.

    Returns ``{"checked", "truncated", "proposals", "unresolved"}``.  Only
    unresolvable rows count towards ``checked``/``limit`` — a healthy library
    produces an empty report for the price of the resolve calls the scan does
    anyway.  Never writes, never touches the filesystem beyond reads.
    """
    with closing(database._get_connection()) as conn:
        if file_ids is not None:
            if not file_ids:
                return {"checked": 0, "truncated": False, "proposals": [],
                        "unresolved": []}
            marks = ",".join("?" for _ in file_ids)
            rows = conn.execute(
                f"""SELECT id, track_id, path, size, file_state
                      FROM lib2_track_files
                     WHERE id IN ({marks}) AND path IS NOT NULL AND path <> ''
                       AND COALESCE(file_state,'active')<>'deleted'
                     ORDER BY id""",
                [int(value) for value in file_ids],
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT id, track_id, path, size, file_state
                     FROM lib2_track_files
                    WHERE path IS NOT NULL AND path <> ''
                      AND COALESCE(file_state,'active')<>'deleted'
                    ORDER BY id"""
            ).fetchall()

        proposals: List[Dict[str, Any]] = []
        unresolved: List[Dict[str, Any]] = []
        listings: Dict[str, List[str]] = {}
        checked = 0
        truncated = False

        for row in rows:
            stored = str(row["path"])
            if _paths.resolve_lib2_path(stored, config_manager):
                continue
            if checked >= max(0, int(limit)):
                truncated = True
                break
            checked += 1

            entry: Dict[str, Any] = {
                "file_id": int(row["id"]),
                "track_id": row["track_id"],
                "stored_path": stored,
                "file_state": row["file_state"],
                "candidate_path": None,
                "proposed_stored_path": None,
                "status": "no_candidate",
                "reason": "",
                "alternatives": [],
            }

            directory = _paths.resolve_lib2_directory(stored, config_manager)
            if not directory:
                entry.update(status="directory_unresolved",
                             reason="containing directory not reachable")
                unresolved.append(entry)
                continue
            entry["directory"] = directory

            if directory not in listings:
                listings[directory] = _listing(directory)
            match = match_drifted_filename(
                os.path.basename(stored.replace("\\", "/")),
                listings[directory],
                expected_size=row["size"],
                size_of=lambda name, _dir=directory: (
                    os.path.getsize(os.path.join(_dir, name))
                    if os.path.exists(os.path.join(_dir, name)) else None
                ),
                converted=True,
            )
            entry["reason"] = match.reason
            entry["alternatives"] = list(match.alternatives)
            if match.status != "proposed" or not match.basename:
                entry["status"] = match.status
                unresolved.append(entry)
                continue

            proposed_stored = _stored_sibling(stored, match.basename)
            if _claimed_by_other_row(conn, int(row["id"]), proposed_stored):
                entry.update(status="claimed",
                             reason="candidate already indexed by another file row")
                unresolved.append(entry)
                continue
            entry.update(status="proposed",
                         candidate_path=os.path.join(directory, match.basename),
                         proposed_stored_path=proposed_stored)
            proposals.append(entry)

        return {"checked": checked, "truncated": truncated,
                "proposals": proposals, "unresolved": unresolved}


def _refresh_converted_facts(conn, file_id: int, target: str) -> None:
    """A file converted in place (#2864): the row's format, size, bitrate and
    tier described the old file. They are read from the new one; what can't
    be read is cleared, never left saying FLAC for an Opus file."""
    from core.imports.file_ops import probe_audio_quality
    from core.library2.status import quality_tier
    q = None
    try:
        q = probe_audio_quality(target)
    except Exception as exc:  # noqa: BLE001 - the repoint stands without the facts
        logger.debug("converted file probe failed (%s): %s", target, exc)
    fmt = str(getattr(q, "format", "") or os.path.splitext(target)[1].lstrip(".")).lower()
    bitrate = getattr(q, "bitrate", None)
    bit_depth = getattr(q, "bit_depth", None)
    try:
        size = os.path.getsize(target)
    except OSError:
        size = None
    conn.execute(
        """UPDATE lib2_track_files
              SET format=?, bitrate=?, sample_rate=?, bit_depth=?, size=?, quality_tier=?,
                  content_hash=NULL, acquired_quality_json=NULL, profile_rank=NULL
            WHERE id=?""",
        (fmt, bitrate, getattr(q, "sample_rate", None), bit_depth, size,
         quality_tier(fmt, bitrate, bit_depth), int(file_id)))


def apply_path_drift_fix(
    database,
    file_id: int,
    candidate_path: str,
    *,
    config_manager: Any = None,
) -> Dict[str, Any]:
    """Repoint one index row at a proposed file after re-checking everything.

    The proposal may be minutes or days old, so every precondition is verified
    again here: the row must still exist, must still fail to resolve (someone
    else may have fixed it), the candidate must still be a real file, and no
    other row may have claimed it meanwhile.  No file is moved, created or
    deleted — this only repairs the index.
    """
    conn = database._get_connection()
    try:
        row = conn.execute(
            "SELECT id, track_id, path, file_state FROM lib2_track_files WHERE id=?",
            (int(file_id),),
        ).fetchone()
        if row is None:
            return {"success": False, "error": "File row no longer exists"}
        stored = str(row["path"] or "")
        if _paths.resolve_lib2_path(stored, config_manager):
            return {"success": False,
                    "error": "Stored path resolves again — rescan before applying"}

        target = str(candidate_path or "").strip()
        if not target or not os.path.isfile(target):
            return {"success": False, "error": "Proposed file no longer exists"}

        proposed_stored = _stored_sibling(stored, os.path.basename(target))
        if _claimed_by_other_row(conn, int(file_id), proposed_stored):
            return {"success": False,
                    "error": "Proposed file is already indexed by another row"}
        if not _paths.resolve_lib2_path(proposed_stored, config_manager):
            return {"success": False,
                    "error": "Proposed path does not resolve in this namespace"}

        conn.execute(
            """UPDATE lib2_track_files
                  SET path=?, missing_scan_count=0, missing_since=NULL,
                      updated_at=CURRENT_TIMESTAMP
                WHERE id=?""",
            (proposed_stored, int(file_id)),
        )
        if os.path.splitext(stored)[1].lower() != os.path.splitext(target)[1].lower():
            _refresh_converted_facts(conn, int(file_id), target)
        if str(row["file_state"] or "active") in ("missing_suspected",
                                                  "missing_confirmed"):
            from core.library2.track_files import set_file_state
            set_file_state(conn, int(file_id), "active")

        conn.commit()
        return {"success": True, "action": "path_repointed",
                "path": proposed_stored}
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        logger.error("path drift apply failed (%s): %s", file_id, exc, exc_info=True)
        return {"success": False, "error": str(exc)}
    finally:
        conn.close()


def reconcile_imported_path_drift(
    database,
    *,
    batch_size: int = DEFAULT_LIMIT,
    config_manager: Any = None,
    after: int = 0,
    progress: Optional[Callable[[int, int, int], Any]] = None,
) -> Dict[str, int]:
    """Repair safe legacy filename drift before the migration gate opens.

    Only rows imported from Legacy participate. The existing conservative
    matcher and apply guards decide what is safe; anything ambiguous is merely
    observed so it becomes ``missing_suspected`` instead of false ownership or
    a redownload. Paging by id keeps large upgrades bounded without stalls.

    ``after`` is the last file an interrupted run was done with. ``progress``
    gets files looked at, files in all and the last one's id. a batch that
    can't be read is left for the scans, the rest is still looked at.
    """
    stats = {"checked": 0, "repointed": 0, "unresolved": 0, "protected": 0}
    after = max(0, int(after or 0))
    size = max(1, int(batch_size))
    imported = ("legacy_import_run_id IS NOT NULL AND path IS NOT NULL "
                "AND TRIM(path)<>'' AND COALESCE(file_state,'active')<>'deleted'")
    with closing(database._get_connection()) as conn:
        total, done = (int(n or 0) for n in conn.execute(
            f"SELECT COUNT(*), SUM(id<=?) FROM lib2_track_files WHERE {imported}",
            (after,)).fetchone())
    if progress and total:
        progress(done, total, after)
    while True:
        with closing(database._get_connection()) as conn:
            ids = [int(row[0]) for row in conn.execute(
                f"SELECT id FROM lib2_track_files WHERE id>? AND {imported} "
                "ORDER BY id LIMIT ?", (after, size),
            ).fetchall()]
        if not ids:
            break
        try:
            go_on = _reconcile_batch(database, ids, stats, size, config_manager)
        except Exception as exc:  # noqa: BLE001 - one bad file name or a share that hiccups
            if not stats.get("failed_batches"):
                logger.warning("path drift: %d files not checked: %s", len(ids), exc, exc_info=True)
            stats["failed_batches"] = stats.get("failed_batches", 0) + 1
            go_on = True
        after = ids[-1]
        done += len(ids)
        if progress:
            progress(min(done, total), total, after)
        if not go_on:
            break
    return stats


def _reconcile_batch(database: Any, ids: List[int], stats: Dict[str, int], size: int,
                     config_manager: Any) -> bool:
    """one batch of it. false: the drive isn't there, the rest is no use"""
    report = scan_path_drift(
        database, file_ids=ids, limit=len(ids), config_manager=config_manager,
    )
    stats["checked"] += int(report.get("checked") or 0)
    unresolved = {int(row["file_id"]) for row in report.get("unresolved", [])}
    for proposal in report.get("proposals", []):
        result = apply_path_drift_fix(
            database, int(proposal["file_id"]), proposal["candidate_path"],
            config_manager=config_manager,
        )
        if result.get("success"):
            stats["repointed"] += 1
        else:
            unresolved.add(int(proposal["file_id"]))
    if (stats["checked"] == len(ids) and len(ids) >= min(size, 50)
            and len(unresolved) == len(ids) and not stats["repointed"]
            and _storage_unreachable(database, ids, config_manager)):
        # the first batch found nothing at all and the storage it lives on
        # is not there: an unmounted library, not 300k renamed files.
        # walking the rest resolves every row three times for the same
        # answer, inside the upgrade barrier. leave them for the scans
        # that run once the drive is back.
        logger.warning("path drift: library storage unreachable, skipping the walk "
                       "(%d files checked, none found)", len(ids))
        stats["skipped_unreachable"] = 1
        return False
    if unresolved:
        from core.library2.scan import rescan_files
        observed = rescan_files(database, file_ids=sorted(unresolved))
        stats["protected"] += int(observed.get("missing") or 0)
        stats["unresolved"] += len(unresolved)
    return True


def _tail(path: Any) -> Tuple[str, ...]:
    return tuple(part for part in str(path or "").replace("\\", "/").split("/") if part)[-2:]


def found_by_fallback(stored: Any, found: Any) -> bool:
    """Whether a stored path resolved to a file whose album folder or file
    name is not the one it names. A path that differs only above the album
    folder is a mount or root (``path_repoint``'s job), not this."""
    return bool(stored) and bool(found) and _tail(stored) != _tail(found)


def same_song_spelled_otherwise(stored: Any, found: Any) -> bool:
    """the found file is the record's own song under its own album folder,
    spelled another way: the colon dropped, the dash after the number gone.
    a file under another album folder, or another numbered title, is only
    the resolver's guess for today and never written into the record
    (a fallback finds New/01.flac for Old/01.flac by its name alone)"""
    from core.library.path_resolver import _numbered, _same_album_folder
    a = str(stored or "").replace("\\", "/").rstrip("/").split("/")
    b = str(found or "").replace("\\", "/").rstrip("/").split("/")
    if len(a) < 2 or len(b) < 2 or not _same_album_folder(b[-2], a[-2]):
        return False
    want = _numbered(os.path.splitext(a[-1])[0])
    return want is not None and want == _numbered(os.path.splitext(b[-1])[0])


def follow_found_paths(database, rows: Sequence[Dict[str, Any]], *,
                       config_manager: Any = None) -> Dict[int, str]:
    """Point records at the file the resolver found for them by a fallback.

    A record of ``FS3: VIRTUA CLOUDS 3/04 - Title.mp3`` (a media server's
    made-up path, or a file renamed outside SoulSync) whose file the resolver
    finds as ``FS3 VIRTUA CLOUDS 3/04 Title.mp3`` names that file from now
    on: every later lookup is the path itself, not a walk through the
    artist's folders, and a playback, a delete or a retag acts on what was
    found (Discord, Dec 17). The record keeps its id, so plays, ratings and
    playlists stay where they are.

    ``rows`` carry ``id``, ``path`` and ``_found`` (where it resolved). The
    new path keeps the record's own spelling (its root, its separators) when
    that spelling finds the same file, else it is the found path. Never when
    another record holds that path. Nothing on disk is touched.
    ``{file id: new path}``; never raises."""
    moved: Dict[int, str] = {}
    if not rows:
        return moved
    try:
        # the disk first, with no connection open (a slow share never holds one)
        wanted = []
        for row in rows:
            stored, found = str(row.get("path") or ""), str(row.get("_found") or "")
            if (not found_by_fallback(stored, found)
                    or not same_song_spelled_otherwise(stored, found)
                    or not os.path.isfile(found)):
                continue
            target = found
            for spelling in _paths._path_where_found(stored, found):
                if spelling in (found, found.replace("\\", "/")):
                    continue
                real = (_paths.resolve_lib2_path(spelling, config_manager)
                        if config_manager is not None else _paths.resolve_lib2_path(spelling))
                try:
                    if real and os.path.samefile(real, found):
                        target = spelling
                        break
                except OSError:
                    continue
            if target != stored:
                wanted.append((int(row["id"]), stored, target, found))
        # two records that found one file: which one is it is a question
        seen: Dict[str, int] = {}
        for *_rest, found in wanted:
            key = os.path.normcase(os.path.realpath(found))
            seen[key] = seen.get(key, 0) + 1
        wanted = [w for w in wanted if seen[os.path.normcase(os.path.realpath(w[3]))] == 1]
        if not wanted:
            return moved
        with closing(database._get_connection()) as conn:
            for file_id, stored, target, _found in wanted:
                if _claimed_by_other_row(conn, file_id, target):
                    continue
                conn.execute(
                    "UPDATE lib2_track_files SET path=?, missing_scan_count=0, missing_since=NULL,"
                    " updated_at=CURRENT_TIMESTAMP WHERE id=? AND path=?",
                    (target, file_id, stored))
                moved[file_id] = target
            conn.commit()
    except Exception as exc:  # noqa: BLE001 - a scan never fails on this
        logger.error("following found files failed: %s", exc, exc_info=True)
        return {}
    if moved:
        logger.info("Library scan: %d record(s) now name the file found for them "
                    "(renamed outside SoulSync, or a server's made-up path)", len(moved))
    return moved


def _storage_unreachable(database, file_ids, config_manager) -> bool:
    """Whether the storage under these rows is down, not merely the files gone."""
    with closing(database._get_connection()) as conn:
        sample = [row[0] for row in conn.execute(
            "SELECT path FROM lib2_track_files WHERE id IN (SELECT value FROM json_each(?)) LIMIT 5",
            (json.dumps([int(i) for i in file_ids]),)).fetchall() if row[0]]
    return bool(sample) and not any(
        _paths.missing_path_root_is_healthy(path, config_manager) for path in sample)


__all__ = [
    "DEFAULT_LIMIT",
    "DriftMatch",
    "apply_path_drift_fix",
    "follow_found_paths",
    "found_by_fallback", "same_song_spelled_otherwise",
    "has_drift_candidate",
    "match_drifted_filename",
    "reconcile_imported_path_drift",
    "split_track_numbering",
    "scan_path_drift",
]
