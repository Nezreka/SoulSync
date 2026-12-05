"""The files follow the catalogue: the approved road.

A finding the user approves that says "this goes into the file" changes the
catalogue first and then hands the files to their owners, now: Re-tag's own
writer for exactly the fields the finding is about (``retag.write_approved``:
the catalogue's effective values, hand-tagged files and locks respected) and
the Reorganize queue for the album, for files inside SoulSync's own folders
only (a media server's file stays where the server keeps it).

A heal nobody approved, a job's live run, asks instead:
``RepairWorker.request_projection``, and Re-tag / Reorganize act by their own
settings. Neither road has a tag codec or a file mover in the job.

The rule behind it: docs/library-v2-data-flow.md; who uses which road:
docs/library-v2-job-map.md.
"""

from __future__ import annotations

import os
from contextlib import closing
from typing import Any, Dict, Iterable

from utils.logging_config import get_logger

logger = get_logger("repair_jobs.follow")


def inside_own_folders(roots_context: Any, paths: Iterable[str], config_manager: Any = None) -> bool:
    """a file inside SoulSync's own folders (the transfer folder, an own
    library). a media server's library file stays where the server keeps it"""
    from core.library2.paths import resolve_lib2_path
    from core.repair_jobs.base import all_library_roots

    def _key(path):
        return os.path.normcase(os.path.realpath(path))

    roots = [_key(r) for r in all_library_roots(roots_context) if r]
    for path in paths:
        here = _key(resolve_lib2_path(path, config_manager=config_manager) or path)
        if any(here == root or here.startswith(root.rstrip(os.sep) + os.sep) for root in roots):
            return True
    return False


def follow_approved(roots_context: Any, track_ids: Iterable[Any], fields: Iterable[str], *,
                    cover: bool = False, reorganize: bool = True,
                    config_manager: Any = None) -> Dict[str, Any]:
    """hand the files of ``track_ids`` to Re-tag (``fields``) and, with
    ``reorganize``, their albums to the Reorganize queue. ``roots_context``
    carries ``db`` and ``transfer_folder`` (the worker or a job's context).
    Returns ``{'tags': write stats, 'reorganize': 'queued' | 'kept_in_place'
    | 'not_queued'}``; what was not asked for is left out."""
    out: Dict[str, Any] = {}
    ids = sorted({int(t) for t in track_ids or () if t is not None})
    if not ids:
        return out
    db = roots_context.db
    marks = ",".join("?" for _ in ids)
    with closing(db._get_connection()) as conn:
        albums = sorted({int(r[0]) for r in conn.execute(
            f"SELECT album_id FROM lib2_tracks WHERE id IN ({marks})", ids)})
        paths = [r[0] for r in conn.execute(
            f"SELECT path FROM lib2_track_files WHERE track_id IN ({marks})"
            " AND COALESCE(file_state,'active')='active'", ids)]
    if not paths:
        return out
    fields = list(fields or ())
    if fields or cover:
        from core.library2.retag import write_approved
        out['tags'] = write_approved(db, ids, fields, cover=cover)
    if reorganize:
        if not inside_own_folders(roots_context, paths, config_manager):
            out['reorganize'] = 'kept_in_place'
        else:
            from core.library2.reorganize_bridge import enqueue_album_reorganize
            out['reorganize'] = 'queued'
            for album_id in albums:
                try:
                    enqueue_album_reorganize(db, album_id)
                except Exception as exc:  # noqa: BLE001 - the catalogue change stands; the move is a follow-up
                    logger.warning("reorganize for album %s not queued: %s", album_id, exc)
                    out['reorganize'] = 'not_queued'
    return out


def follow_note(followed: Dict[str, Any]) -> str:
    """what following the catalogue did to the files, for the fix's message"""
    note = ''
    tags = followed.get('tags') or {}
    if tags.get('failed'):
        note += f"; tags not written to {tags['failed']} file(s)"
    elif tags.get('locked'):
        note += '; the album is locked, its files were left as they are'
    elif tags.get('hand_tagged'):
        note += '; hand-tagged file left as it is'
    if followed.get('reorganize') == 'queued':
        note += '; moving it into its folder'
    return note


__all__ = ["follow_approved", "follow_note", "inside_own_folders"]
