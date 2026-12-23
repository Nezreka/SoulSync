"""What a wish keeps of the album it came from.

An album add put the provider's whole album on every one of its tracks: the
full tracklist, each listed track with its ~180 market codes. Nothing reads
that back (an import asks the provider for the tracklist it files by), and on
a 14,578-track wishlist it made one read of the page 145 seconds of disk
(#2649, #2816). A wish now keeps the album without its tracklist, and the rows
stored before are slimmed once, in the background.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, Optional

from utils.logging_config import get_logger

logger = get_logger("wishlist.stored")

#: metadata key: the rows an older version stored have been slimmed
SLIMMED_KEY = "wishlist_rows_slimmed_v1"
#: how long after a start the one-time pass begins
START_DELAY_SECONDS = 180.0
#: rows read at a time, and the rest between two reads
BATCH = 50
PAUSE_SECONDS = 0.05


def slim_track(data: Any) -> bool:
    """Drop the album's tracklist and the market lists from a wish's track, in
    place. The number of tracks is kept when only the list told it. Returns
    whether anything was dropped."""
    if not isinstance(data, dict):
        return False
    dropped = data.pop("available_markets", None) is not None
    album = data.get("album")
    if not isinstance(album, dict):
        return dropped
    dropped = album.pop("available_markets", None) is not None or dropped
    listed = album.get("tracks")
    if not isinstance(listed, (dict, list)):
        return dropped
    del album["tracks"]
    if not album.get("total_tracks"):
        items = listed.get("items") or listed.get("data") or [] if isinstance(listed, dict) else listed
        total = (listed.get("total") if isinstance(listed, dict) else None) or (
            len(items) if isinstance(items, list) else 0)
        if total:
            album["total_tracks"] = total
    return True


def slim_json(raw: Any) -> Optional[str]:
    """The stored text without what a wish doesn't keep, or None when there is
    nothing to drop (or it isn't readable: it stays as it is)."""
    text = raw if isinstance(raw, str) else ""
    if '"tracks"' not in text and '"available_markets"' not in text:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return json.dumps(data) if slim_track(data) else None


def slim_stored_rows(database: Any, *, should_stop: Callable[[], bool] = lambda: False,
                     pause: float = PAUSE_SECONDS) -> int:
    """Slim the rows older versions stored, once per database, then index what
    the request pages ask for. A few rows at a time, each write its own short
    transaction; a row that changed meanwhile keeps its new content."""
    if database.get_metadata(SLIMMED_KEY):
        return 0
    slimmed, after = 0, 0
    while True:
        if should_stop():
            return slimmed
        with database._get_connection() as conn:
            rows = conn.execute(
                "SELECT id, spotify_data FROM wishlist_tracks WHERE id > ? ORDER BY id LIMIT ?",
                (after, BATCH)).fetchall()
            if not rows:
                break
            after = rows[-1][0]
            changes = [(slim, row[0], row[1]) for row in rows if (slim := slim_json(row[1])) is not None]
            if changes:
                conn.executemany(
                    "UPDATE wishlist_tracks SET spotify_data = ? WHERE id = ? AND spotify_data = ?", changes)
                conn.commit()
                slimmed += len(changes)
        if pause:
            time.sleep(pause)
    with database._get_connection() as conn:
        # who has requests waiting, without opening a row. here and not at the
        # start: over the big rows it would read the whole wishlist to build
        database._ensure_music_request_schema(conn.cursor())
        conn.execute("CREATE INDEX IF NOT EXISTS idx_wishlist_profile_request "
                     "ON wishlist_tracks (profile_id, request_status)")
        conn.commit()
    database.set_metadata(SLIMMED_KEY, str(slimmed))
    if slimmed:
        logger.info("wishlist: %d stored tracks no longer carry their album's whole tracklist", slimmed)
    return slimmed


def start_slimming(get_database: Callable[[], Any], delay: float = START_DELAY_SECONDS) -> threading.Timer:
    """The one-time pass, in the background a while after the start."""
    def run() -> None:
        try:
            database = get_database()
            from core.library2.migration_gate import migration_required
            if migration_required(database):
                return  # the library upgrade has the database: the next start does it
            slim_stored_rows(database)
        except Exception as exc:  # noqa: BLE001 - the rows work as they are
            logger.warning("wishlist rows not slimmed, the next start tries again: %s", exc)

    timer = threading.Timer(delay, run)
    timer.daemon = True
    timer.name = "wishlist-slim"
    timer.start()
    return timer


__all__ = ["SLIMMED_KEY", "slim_json", "slim_stored_rows", "slim_track", "start_slimming"]
