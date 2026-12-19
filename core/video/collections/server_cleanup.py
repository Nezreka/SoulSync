"""Bulk server-collection deletion as a background job with live progress.

Deleting N collections is N×2 server round-trips — a Kometa cleanup can be
thousands (Boulder's first run: 1,500), which is far too long for one HTTP
request. So the delete endpoint starts THIS job and returns immediately; the
studio follows along over socketio ('collections:cleanup', throttled to ~1/s
via the shared JobChannel) with a status endpoint as the polling fallback.

Managed collections get their sync-ledger row cleared on successful delete (no
ghost tracking; the next sync recreates them while their definition stays
enabled). Definitions and titles are never touched.
"""

from __future__ import annotations

import threading

from core.video.collections.job_channel import JobChannel
from utils.logging_config import get_logger

logger = get_logger("video.collections.cleanup")

_channel = JobChannel("collections:cleanup",
                      {"done": 0, "total": 0, "deleted": 0, "failed": 0,
                       "name": None, "error": None})
_JOB = _channel.job          # same dict — tests and callers poke it directly


def set_cleanup_progress_emitter(fn) -> None:
    _channel.set_emitter(fn)


def status() -> dict:
    """The job's current state (polling fallback for socket-less clients)."""
    return _channel.status()


def start_delete(db, ids, *, source=None) -> dict:
    """Start deleting ``ids`` in the background. Returns {ok, total} immediately,
    or {ok: False, error} when a cleanup is already running / no server."""
    ids = [str(i) for i in (ids or []) if str(i).strip()]
    if not ids:
        return {"ok": False, "error": "ids are required"}
    if source is None:
        from core.video.collections.sync import get_collection_source
        source = get_collection_source()
    if source is None or not hasattr(source, "delete_collection"):
        return {"ok": False, "error": "No video server configured (or it can't do collections)"}
    if not _channel.acquire(total=len(ids)):
        return {"ok": False, "error": "a collection cleanup is already running"}
    threading.Thread(target=_run, args=(db, ids, source),
                     name="collection-cleanup", daemon=True).start()
    return {"ok": True, "total": len(ids)}


def _run(db, ids, source) -> None:
    try:
        run_delete(db, ids, source)
    except Exception as e:   # noqa: BLE001 - the thread must never die silently
        logger.exception("collection cleanup crashed")
        _JOB.update(phase="error", error=str(e))
    finally:
        _channel.release()


def run_delete(db, ids, source) -> dict:
    """The actual per-id delete loop (factored out so tests drive it directly).
    Names are best-effort (from the ledger); one failure never stops the rest."""
    ledger = {}
    try:
        for s in db.list_collection_syncs():
            if s.get("server_source") == source.server_name and s.get("server_id"):
                ledger[str(s["server_id"])] = s
    except Exception:   # noqa: BLE001 - ledger cleanup is secondary to the delete
        logger.debug("ledger read failed for cleanup", exc_info=True)

    _JOB.update(phase="running")
    deleted = failed = 0
    for i, sid in enumerate(ids):
        entry = ledger.get(sid)
        try:
            r = source.delete_collection(sid)
        except Exception as e:   # noqa: BLE001 - keep going; count it
            r = {"ok": False, "error": str(e)}
        if r.get("ok"):
            deleted += 1
            if entry and entry.get("definition_id") is not None:
                db.delete_collection_sync(entry["definition_id"])
        else:
            failed += 1
            logger.warning("cleanup: delete failed for %s: %s", sid, r.get("error"))
        _JOB.update(done=i + 1, deleted=deleted, failed=failed,
                    name=(entry or {}).get("definition_name"))
        _channel.emit()
    _JOB["phase"] = "done"
    return {"ok": True, "deleted": deleted, "failed": failed}


# ── adopt: bring a foreign server collection under SoulSync management ───────
# the presentation fields a sync can push; an adopted collection pushes one
# only when it differs from what the server is known to have
ADOPT_META_FIELDS = ("sort_order", "summary", "pinned", "collection_mode")


def adopt_baseline(row) -> dict:
    """The presentation values to record as the server's (from a definition)."""
    return {"sort_order": row.get("sort_order") or "release",
            "summary": row.get("summary") or None,
            "pinned": bool(row.get("pinned")),
            "collection_mode": row.get("collection_mode") or None}


def adopt_collections(db, items, *, source=None) -> dict:
    """Convert existing server collections (Kometa's, hand-made) into SoulSync-
    managed definitions — the migration path that beats delete-and-rebuild.

    Per collection: read its CURRENT members, map them to library items, store a
    portable membership snapshot ({source: 'static', tmdb_ids}) and bind the
    ledger so the next sync updates THIS server object instead of creating one.

    Deliberate safety choices:
      * sync_mode 'append' — members we couldn't map (no tmdb id) must never be
        stripped by a 'sync'-mode diff; the user can flip to sync later.
      * keep_server_art — the collection's existing poster is the user's choice;
        default-on art generation skips it (Auto artwork still works on demand).

    ``items`` = [{server_id, name?}]. Returns {adopted: [...], skipped: [...]}.
    """
    if source is None:
        from core.video.collections.sync import get_collection_source
        source = get_collection_source()
    if source is None or not hasattr(source, "collection_member_ids"):
        return {"ok": False, "error": "No video server configured (or it can't do collections)"}

    managed = set()
    try:
        for s in db.list_collection_syncs():
            if s.get("server_source") == source.server_name and s.get("server_id"):
                managed.add(str(s["server_id"]))
    except Exception:   # noqa: BLE001 - worst case we re-check per item below
        logger.debug("ledger read failed for adopt", exc_info=True)

    adopted, skipped = [], []
    for item in items or []:
        sid = str((item or {}).get("server_id") or "").strip()
        if not sid:
            continue
        if sid in managed:
            skipped.append({"server_id": sid, "reason": "already managed by SoulSync"})
            continue
        try:
            member_ids = source.collection_member_ids(sid)
        except Exception as e:   # noqa: BLE001 - keep going; report per collection
            skipped.append({"server_id": sid, "reason": f"member read failed: {e}"})
            continue
        if member_ids is None:
            skipped.append({"server_id": sid, "reason": "collection no longer exists"})
            continue
        rows = db.items_by_server_ids(member_ids, server_source=source.server_name)
        mapped = [r for r in rows if r.get("tmdb_id") is not None]
        if not mapped:
            skipped.append({"server_id": sid, "reason": "no members matched to the library"})
            continue
        # Majority kind decides the media type (a BoxSet can't tell us itself).
        movies = sum(1 for r in mapped if r["kind"] == "movie")
        media_type = "movie" if movies * 2 >= len(mapped) else "show"
        tmdb_ids = sorted({int(r["tmdb_id"]) for r in mapped if r["kind"] == media_type})
        name = (str((item or {}).get("name") or "").strip()
                or f"Adopted collection {sid}")
        # start from the server's own presentation (#2790 "keep Plex
        # unchanged"): its sort and summary become ours, and are recorded as
        # the last known server values, so a sync pushes only what the user
        # later changes in SoulSync
        meta = {}
        if hasattr(source, "collection_meta"):
            try:
                meta = source.collection_meta(sid) or {}
            except Exception:   # noqa: BLE001 - unknown presentation: nothing is pushed anyway
                logger.debug("adopt: reading the presentation of %s failed", sid, exc_info=True)
        sort_order = meta.get("sort_order") or "release"
        summary = meta.get("summary") or None
        did = db.create_collection_definition(
            name, kind="list", media_type=media_type,
            definition={"source": "static", "tmdb_ids": tmdb_ids, "keep_server_art": True},
            summary=summary, sort_order=sort_order, sync_mode="append",
            wishlist_missing=False, enabled=True)
        if did is None:
            skipped.append({"server_id": sid, "reason": "could not create the definition"})
            continue
        if hasattr(db, "set_collection_adopt_meta"):
            db.set_collection_adopt_meta(did, adopt_baseline(
                {"sort_order": sort_order, "summary": summary, "pinned": False,
                 "collection_mode": None}))
        db.record_collection_sync(did, server_source=source.server_name, server_id=sid,
                                  members_sig="adopted", member_count=len(member_ids))
        adopted.append({"definition_id": did, "server_id": sid, "name": name,
                        "media_type": media_type, "members": len(member_ids),
                        "mapped": len(tmdb_ids)})
    return {"ok": True, "adopted": adopted, "skipped": skipped}


__all__ = ["start_delete", "run_delete", "status", "set_cleanup_progress_emitter",
           "adopt_collections", "adopt_baseline", "ADOPT_META_FIELDS"]
