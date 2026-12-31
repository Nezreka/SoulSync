"""Approving a quarantined copy of a song the library has by now (#3040).

A copy goes to quarantine, the retry finds another one, and somebody approves
the first one later. The import only looked at its own path, so a FLAC landed
next to the M4A that had arrived in the meantime, and the song had two files.
Now the approve says what becomes of the library's copy: replaced (to the
deleted folder, like an upgrade), or kept beside the new one.
"""

from __future__ import annotations

import os
from contextlib import closing
from types import SimpleNamespace
from typing import Any, Dict, Optional

from core.imports.context import (
    get_import_clean_artist, get_import_clean_title, get_import_context_album, get_import_context_artist)
from utils.logging_config import get_logger

logger = get_logger("imports.approve_over_copy")

REPLACE, KEEP_BOTH = "replace", "keep_both"
CHOICES = (REPLACE, KEEP_BOTH)
#: what the approve decided, for the import it starts. read by the pipeline
REPLACES, BESIDE = "_approved_replaces_library_copy", "_approved_beside_library_copy"


def _track_of(database, config, context: Dict[str, Any]) -> Optional[int]:
    """the library song this import lands on: the one the download was started
    for, or the one with its title and artist on the same album. a copy on
    another album is another release's song, that one is left alone"""
    from core.library2.autolink import context_track_id
    from core.library2.catalogue_identity import resolve_native_id
    direct = context_track_id(context)
    if direct:
        with closing(database._get_connection()) as conn:
            found = conn.execute("SELECT id FROM lib2_tracks WHERE id=?",
                                 (resolve_native_id(conn, "track", direct),)).fetchone()
        if found:
            return int(found[0])
    from core.imports.quarantine_library import _identifiers
    from core.wishlist.library_match import _strict_identity_matches
    title = get_import_clean_title(context, default="")
    said = get_import_context_artist(context)
    artist = get_import_clean_artist(context, default=str((said or {}).get("name") or ""))
    album = str(get_import_context_album(context).get("name") or "")
    if not title or not artist or not album:
        return None
    ids = _identifiers(context)
    for row in database.get_quarantine_library_candidates(
            title, [artist], ids, config.get_active_media_server()):
        if row.get("_history_only") or row.get("file_state", "active") != "active":
            continue
        if ids.get("isrc") and row.get("isrc") and ids["isrc"].casefold() != str(row["isrc"]).casefold():
            continue
        if _strict_identity_matches(SimpleNamespace(**row), title, artist, album, True):
            return int(row["id"])
    return None


def library_copy(database, config, context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """the file the library has of this very song, None when there is none on
    disk. asked under the library the import goes into. never raises: without
    an answer the approve does what it always did"""
    from core.imports.paths import import_owner_id
    from core.library_scope import library_scope, scope_for_owner
    try:
        with library_scope(scope_for_owner(import_owner_id(context))):
            track_id = _track_of(database, config, context)
            if not track_id:
                return None
            from core.imports.pipeline import _load_upgrade_snapshot
            snapshot = _load_upgrade_snapshot(track_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not check the library for the approved song: %s", exc)
        return None
    path = snapshot.primary_resolved_path
    if not path or not os.path.isfile(path):
        return None
    return {"track_id": track_id, "path": path, "verified": snapshot.verified,
            "profile": snapshot.profile}


def _describe(path: str, ext: str = "") -> Dict[str, Any]:
    from core.imports.file_ops import probe_audio_quality
    from core.library2.use_my_file import describe_file
    quality = probe_audio_quality(path, ext=ext)
    seen = describe_file(path)
    return {"quality": quality.label() if quality else (ext or os.path.splitext(path)[1]).lstrip(".").upper(),
            "duration_ms": seen.get("duration_ms"), "size": seen.get("size")}


def compare(copy: Dict[str, Any], incoming_path: str, ext: str, context: Dict[str, Any]) -> Dict[str, Any]:
    """both copies in words, and ``better``: whether the approved one is worth
    taking the library copy's place when nobody is there to ask"""
    from core.imports.file_ops import probe_audio_quality
    from core.imports.quality_replace import is_quality_gain
    better = is_quality_gain(probe_audio_quality(copy["path"]),
                             probe_audio_quality(incoming_path, ext=ext), copy["profile"])
    if copy["verified"] and str(context.get("_acoustid_result") or "").lower() in ("fail", "skip"):
        better = False      # one is known to be the song, the other is held for not being it
    return {
        "library_copy": {**_describe(copy["path"]), "filename": os.path.basename(copy["path"]),
                         "verified": copy["verified"]},
        "this_copy": _describe(incoming_path, ext),
        "better": better,
    }


def apply_choice(context: Dict[str, Any], copy: Optional[Dict[str, Any]], choice: Optional[str]) -> None:
    """tell the import what was decided. replacing is an upgrade somebody
    decided by hand: it gets the marker an upgrade has, which a sidecar can't
    carry, and with it the same lock, retire and undo"""
    context.pop(REPLACES, None)
    context.pop(BESIDE, None)
    if copy is None or choice not in CHOICES:
        return
    if choice == KEEP_BOTH:
        context[BESIDE] = True
        return
    from core.imports.upgrade_intent import attach_upgrade_intent, issue_upgrade_intent
    attach_upgrade_intent(context, issue_upgrade_intent(copy["track_id"], origin="quarantine_approved"))
    context[REPLACES] = True
    # the new file goes to the song whose file it replaces
    if not isinstance(context.get("lib2_entity"), dict) or not context["lib2_entity"].get("track_id"):
        context["lib2_entity"] = {"track_id": copy["track_id"]}
