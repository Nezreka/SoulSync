"""downloads a restart cut off (#3140).

a running download lives in memory. what it was asked for is written down when
it starts (sync_history), and its end closes the row, a cancel too. so a row
nobody closed is a download SoulSync stopped in the middle of, and the songs
that hadn't come yet were on no list and in no library: gone without a word.
the next start puts them on the wishlist, which already keeps tries, owner and
quality through a restart, and stays the one queue there is.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

from utils.logging_config import get_logger

logger = get_logger("downloads.interrupted")

# older than this and nobody is waiting for it any more
DAYS = 7
WHY = "SoulSync restarted before it was downloaded"


def _json(text: Any, empty: Any) -> Any:
    try:
        got = json.loads(text) if text else empty
    except (TypeError, ValueError):
        return empty
    return got if isinstance(got, type(empty)) else empty


def _cut_off(db, running) -> List[Dict[str, Any]]:
    """the downloads without an end. a sync to a media server (sync_…) keeps
    its own rows here and runs again by itself."""
    conn = db._get_connection()
    try:
        rows = conn.execute(
            """SELECT batch_id, playlist_id, playlist_name, sync_type, tracks_json, artist_context, album_context,
                      is_album_download, playlist_folder_mode, source_page, profile_id, quality_profile_id
                 FROM sync_history
                WHERE completed_at IS NULL AND substr(batch_id, 1, 5) <> 'sync_'
                  AND started_at >= datetime('now', ?)
                ORDER BY id""", (f"-{DAYS} days",)).fetchall()
    finally:
        conn.close()
    names = ("batch_id", "playlist_id", "playlist_name", "sync_type", "tracks_json", "artist_context", "album_context",
             "is_album_download", "playlist_folder_mode", "source_page", "profile_id", "quality_profile_id")
    return [dict(zip(names, tuple(r), strict=True)) for r in rows if r[0] not in running]


def _missing(db, run: Dict[str, Any], tracks: List[dict], batch: Dict[str, Any], allow_duplicates: bool) -> List[dict]:
    from core.downloads.master import preview_ownership
    asked = [{**t, "_original_index": i} for i, t in enumerate(tracks)]
    owned = {r["track_index"] for r in preview_ownership(
        db, asked, album_context=batch["album_context"], artist_context=batch["artist_context"],
        is_album=batch["is_album_download"], profile_id=batch["profile_id"],
        source=batch["batch_source"], allow_duplicates=allow_duplicates) if r["found"]}
    return [t for i, t in enumerate(tracks) if i not in owned]


def rescue(db, *, wishlist_service=None, running=(), allow_duplicates: bool = True) -> Dict[str, int]:
    """put what never came on the wishlist and close the rows.
    -> {"runs", "songs"}: how many downloads were cut off, how many songs went on"""
    from core.downloads.history import detect_sync_source
    from core.downloads.wishlist_failed import add_failed_tracks_to_wishlist
    runs = songs = 0
    for run in _cut_off(db, set(running)):
        tracks = [t for t in _json(run["tracks_json"], []) if isinstance(t, dict)]
        batch = {
            "playlist_id": run["playlist_id"], "playlist_name": run["playlist_name"] or "Unknown Playlist",
            "profile_id": run["profile_id"] or 1, "is_album_download": bool(run["is_album_download"]),
            "album_context": _json(run["album_context"], {}) or None,
            "artist_context": _json(run["artist_context"], {}) or None,
            "batch_source": detect_sync_source(str(run["playlist_id"] or "")),
            "organize_by_playlist": bool(run["playlist_folder_mode"]) and run["source_page"] == "automation",
        }
        try:
            # a wishlist run's songs never left the wishlist
            missing = [] if run["sync_type"] == "wishlist" else _missing(db, run, tracks, batch, allow_duplicates)
            if missing:
                if wishlist_service is None:
                    from core.wishlist_service import get_wishlist_service
                    wishlist_service = get_wishlist_service()
                failed = [{
                    "track_name": t.get("name") or "", "artist_name": _artist(t), "track_data": t,
                    "quality_profile_id": t.get("quality_profile_id") or run["quality_profile_id"],
                    "failure_reason": WHY,
                    # it was never really tried: the first try still comes
                    "attempt_stamped": True,
                } for t in missing]
                for at in range(0, len(failed), 50):         # the most one call adds
                    songs += add_failed_tracks_to_wishlist(batch, failed[at:at + 50], wishlist_service)["tracks_added"]
            runs += run["sync_type"] != "wishlist"
            db.update_sync_history_completion(run["batch_id"], tracks_found=len(tracks) - len(missing),
                                              tracks_downloaded=0, tracks_failed=len(missing))
        except Exception:  # noqa: BLE001 - the row stays open: the next start tries again
            logger.warning("couldn't pick up the download of %r a restart cut off", run["playlist_name"], exc_info=True)
    if songs:
        logger.info("%d song(s) of %d download(s) a restart cut off are on the wishlist", songs, runs)
    return {"runs": runs, "songs": songs}


def _artist(track: dict) -> str:
    first = (track.get("artists") or [""])[0] if isinstance(track.get("artists"), list) else track.get("artists")
    return str((first.get("name") if isinstance(first, dict) else first) or "")


def start(db, config_get) -> None:
    """once, in the background: matching a big playlist against the library takes a while"""
    import threading

    def _run():
        from core.runtime_state import add_activity_item, download_batches, tasks_lock
        with tasks_lock:
            running = set(download_batches)
        got = rescue(db, running=running, allow_duplicates=config_get("wishlist.allow_duplicate_tracks", True))
        if got["songs"]:
            songs = "1 song" if got["songs"] == 1 else f"{got['songs']} songs"
            add_activity_item("⬇️", "Picked up after the restart",
                              f"{songs} that hadn't been downloaded yet went on the wishlist", "Now")

    threading.Thread(target=_run, name="interrupted-downloads", daemon=True).start()
