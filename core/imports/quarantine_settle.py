"""after quarantined files are deleted: settle what they were downloaded for (#2519).

two versions of a song come in, one goes into the library and the other is
quarantined. deleting the quarantined one used to delete a file and nothing
else: the request stayed on the wishlist (and was hunted again), and the
version that went in could sit there without the media server being told.

for each deleted entry's track (read from its sidecar before the delete),
the same strict "the library owns it" check the post-batch cleanup uses
(core.wishlist.library_match.find_owned_match): owned, its wishlist row goes
(reason already owned) and one library scan is asked for. not owned, the
request stays, because then nothing has met it yet."""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("imports.quarantine_settle")


def _key(ti: Dict[str, Any]) -> str:
    names = ti.get("artists") or []
    first = names[0] if names else ""
    if isinstance(first, dict):
        first = first.get("name", "")
    return f"{ti.get('id') or ''}|{str(ti.get('name') or '').lower()}|{str(first).lower()}"


def settle_deleted(track_infos: Iterable[Optional[Dict[str, Any]]], *,
                   database: Any,
                   active_server: str,
                   remove_owned: Callable[[Dict[str, Any], Any], bool],
                   request_scan: Optional[Callable[[str], Any]] = None) -> Dict[str, int]:
    """``{owned, removed}`` for the deleted entries' tracks. ``remove_owned``
    clears one track's wishlist row given (track_info, matched path)."""
    from core.wishlist.library_match import find_owned_match, wishlist_row_requires_album

    from core.wishlist.improvement import is_improvement_source

    seen = set()
    owned = removed = 0
    for ti in track_infos:
        if not isinstance(ti, dict) or not ti.get("name") or not ti.get("artists"):
            continue
        # a wish for a better copy (an enhance, an upgrade, a forced
        # re-download) isn't met by the library owning a copy
        if ti.get("_forced") or is_improvement_source(ti.get("source_info")):
            continue
        key = _key(ti)
        if key in seen:
            continue
        seen.add(key)
        album = ti.get("album")
        album_name = album.get("name") if isinstance(album, dict) else album
        try:
            match = find_owned_match(
                database, ti["name"], ti["artists"], album_name, active_server,
                strict_identity=True, require_album=wishlist_row_requires_album(ti),
                duration_ms=ti.get("duration_ms"), log=logger, log_prefix="[Quarantine]")
        except Exception as exc:  # noqa: BLE001 - one track can't stop the rest
            logger.warning("[Quarantine] owned check failed for %r: %s", ti.get("name"), exc)
            continue
        if not match:
            continue
        owned += 1
        db_track = match[0]
        try:
            if remove_owned(ti, getattr(db_track, "file_path", None)):
                removed += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Quarantine] wishlist row not cleared for %r: %s", ti.get("name"), exc)
    if owned and request_scan:
        try:
            request_scan("Quarantine cleared: the library has the track")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Quarantine] scan request failed: %s", exc)
    if owned:
        logger.info("[Quarantine] %d deleted entr%s already in the library, %d wishlist row%s cleared",
                    owned, "y" if owned == 1 else "ies", removed, "" if removed == 1 else "s")
    return {"owned": owned, "removed": removed}


def track_infos_for(quarantine_dir: str, entry_ids: List[str]) -> List[Dict[str, Any]]:
    """each entry's track, read before the entries are deleted, with
    ``_forced`` when the download was a forced re-download."""
    from core.imports.quarantine import entry_context
    out = []
    for entry_id in entry_ids:
        try:
            ctx = entry_context(quarantine_dir, entry_id)
        except Exception:  # noqa: BLE001
            ctx = None
        ti = ctx.get("track_info") if isinstance(ctx, dict) else None
        if not isinstance(ti, dict) or not ti.get("name"):
            continue
        ti = dict(ti)
        try:
            from core.imports.pipeline import _batch_force_replace
            ti["_forced"] = bool(_batch_force_replace(ctx))
        except Exception:  # noqa: BLE001 - unknown: treat as forced, keep the wish
            ti["_forced"] = True
        out.append(ti)
    return out


__all__ = ["settle_deleted", "track_infos_for"]
